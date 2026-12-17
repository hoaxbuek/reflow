from contextlib import contextmanager

from fastapi.testclient import TestClient

from lol_agent.features.training import service as training
from lol_agent.app.api import create_app
from lol_agent.core.config import Settings
from lol_agent.data_sources.cn.lcu import ClientError


def test_gold_and_death_goals_reuse_the_same_verification(tmp_path, monkeypatch):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"tg":"tg-token"}'})

    class Client:
        puuid = "account-g"
        ids = [201, 200, 199]

        def account(self):
            return self.puuid

        def history(self, limit, puuid):
            assert puuid == self.puuid
            return [{"game_id": game_id, "started_at": 1_800_000_000_000 + game_id * 1000}
                    for game_id in self.ids]

        def timeline(self, game_id, puuid):
            own = {"participantId": 1, "teamId": 100, "teamPosition": "MIDDLE"}
            other = {"participantId": 6, "teamId": 200, "teamPosition": "MIDDLE"}
            metadata = {"gameId": int(game_id), "platformId": "HN1", "participants": [own, other]}
            death_total = 2 if str(game_id) == "199" else 5
            gold = 3000 if str(game_id) == "199" else 4000
            events = [{"type": "CHAMPION_KILL", "timestamp": 100_000 + index, "victimId": 1}
                      for index in range(death_total)]
            frames = [{"timestamp": 600_000,
                       "participantFrames": {"1": {"totalGold": gold, "minionsKilled": 70},
                                             "6": {"totalGold": 3600, "minionsKilled": 60}},
                       "events": events}]
            return metadata, own, frames

    lcu = Client()

    @contextmanager
    def fake_connect(_):
        yield lcu

    monkeypatch.setattr(training, "connect", fake_connect)
    headers = {"Authorization": "Bearer tg-token"}
    url = "/training/cs-goal"

    with TestClient(create_app(settings)) as client:
        gold = client.post(url, headers=headers, json={"game_id": "199", "metric": "gold", "threshold": 500})
        assert gold.status_code == 200, gold.text
        body = gold.json()
        assert body["metric"] == "gold"
        assert body["threshold"] == 500 and body["max_deficit"] == 500
        assert body["baseline"]["delta"] == -600
        progress = client.get(url, headers=headers).json()
        assert [match["status"] for match in progress["matches"]] == ["met", "met"]
        assert progress["met"] == 2

        deaths = client.post(url, headers=headers, json={"game_id": "199", "metric": "deaths", "threshold": 2})
        assert deaths.status_code == 200, deaths.text
        assert deaths.json()["baseline"]["player_value"] == 2
        assert deaths.json()["baseline"]["status"] == "met"
        progress = client.get(url, headers=headers).json()
        assert [match["status"] for match in progress["matches"]] == ["missed", "missed"]
        assert progress["matches"][0]["player_value"] == 5

        # 阈值超出该指标范围时拒绝写入。
        assert client.post(url, headers=headers, json={"game_id": "199", "metric": "deaths",
                                                       "threshold": 99}).status_code == 422
        assert client.post(url, headers=headers, json={"game_id": "199", "metric": "gold",
                                                       "threshold": 99999}).status_code == 422
        # 新路径与旧路径等价。
        alias = client.get("/training/goal", headers=headers).json()
        assert alias["goal"]["metric"] == "deaths"


def test_cs_goal_uses_following_same_position_matches_and_real_snapshots(tmp_path, monkeypatch):
    tokens = '{"training-a":"training-token-a","training-b":"training-token-b"}'
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": tokens})

    class Client:
        puuid = "account-a"
        history_ids = [107, 106, 105, 104, 103, 102, 101, 100]

        def account(self):
            return self.puuid

        def history(self, limit, puuid):
            assert limit == 20 and puuid == self.puuid
            return [{"game_id": game_id, "started_at": 1_800_000_000_000 + game_id * 1000}
                    for game_id in self.history_ids]

        def timeline(self, game_id, puuid):
            assert puuid == self.puuid
            if str(game_id) == "103":
                raise ClientError("timeline unavailable")
            role = "TOP" if str(game_id) == "102" else "MIDDLE"
            own = {"participantId": 1, "teamId": 100, "teamPosition": role}
            other = {"participantId": 6, "teamId": 200, "teamPosition": role}
            metadata = {"gameId": int(game_id), "platformId": "HN1", "participants": [own, other]}
            entries = {"1": {"minionsKilled": 54, "jungleMinionsKilled": 1},
                       "6": {"minionsKilled": 60, "jungleMinionsKilled": 0}}
            if str(game_id) == "101":
                entries["1"]["minionsKilled"] = 44
            if str(game_id) == "106":
                entries["6"]["minionsKilled"] = 70
            timestamp = 590_000 if str(game_id) == "105" else 600_300
            return metadata, own, [{"timestamp": timestamp, "participantFrames": entries}]

    lcu = Client()

    @contextmanager
    def fake_connect(_):
        yield lcu

    monkeypatch.setattr(training, "connect", fake_connect)
    url = "/training/cs-goal"
    headers = {"Authorization": "Bearer training-token-a"}
    other = {"Authorization": "Bearer training-token-b"}
    with TestClient(create_app(settings)) as client:
        assert 'id="csGoalForm"' in client.get("/").text
        assert client.get("/training.js").status_code == 200
        assert client.get(url).status_code == 401
        assert client.get(url, headers=headers).json()["goal"] is None
        assert client.post(url, headers=headers, json={"game_id": "105"}).status_code == 422
        created = client.post(url, headers=headers, json={"game_id": "101", "max_deficit": 10})
        assert created.status_code == 200, created.text
        assert created.json()["baseline"]["delta"] == -15

        progress = client.get(url, headers=headers).json()
        assert (progress["same_position"], progress["verified"], progress["met"]) == (3, 2, 1)
        assert [(match["game_id"], match["status"]) for match in progress["matches"]] == [
            ("103", "unavailable"), ("104", "met"), ("105", "unavailable"), ("106", "missed"),
        ]
        assert progress["matches"][1]["source"] == "HN1:104@600300ms"
        assert progress["matches"][2]["reason"] == "缺少 10 分钟快照"
        review = "/sessions/training/review"
        question = {"question": "我的补刀训练进度怎么样？"}
        reviewed = client.post(review, headers=headers, json=question).json()
        evidence = reviewed["evidence"][0]
        assert evidence["tool"] == "get_training_progress"
        assert (evidence["verified"], evidence["met"]) == (2, 1)
        assert "[HN1:104@600300ms]" in reviewed["answer"]
        assert "当前训练目标：" in reviewed["answer"]
        assert "10 分钟补刀差较对位最多落后 10 刀" in reviewed["answer"]
        assert client.get(url, headers=other).json()["goal"] is None
        assert client.post(review, headers=other, json=question).json()["evidence"][0]["goal"] is None
        lcu.puuid = "account-b"
        assert client.get(url, headers=headers).json()["goal"] is None
        assert client.post(review, headers=headers, json=question).json()["evidence"][0]["goal"] is None
        lcu.puuid = "account-a"
        lcu.history_ids = [107, 106, 105]
        expired = client.get(url, headers=headers).json()
        assert expired["goal"] and expired["matches"] == [] and expired["notice"]
        expired_review = client.post(review, headers=headers, json=question).json()
        assert expired["notice"] in expired_review["answer"]
        assert client.delete(url, headers=headers).status_code == 204
        assert client.get(url, headers=headers).json()["goal"] is None


def test_chat_goal_note_is_visible_in_training_progress(tmp_path, monkeypatch):
    settings = Settings.from_env({"LOL_DATA_DIR": str(tmp_path), "LOL_API_TOKENS": '{"tg":"tg-token"}'})

    class Client:
        def account(self):
            return "account-note"

    @contextmanager
    def fake_connect(_):
        yield Client()

    monkeypatch.setattr(training, "connect", fake_connect)
    headers = {"Authorization": "Bearer tg-token"}
    review = "/sessions/training/review"
    resume = "/sessions/training/resume"
    with TestClient(create_app(settings)) as client:
        first = client.post(
            review,
            headers=headers,
            json={"question": "计算：1+1", "plan": ["calculate"], "review_plan": True, "training_goal": "复盘回城"},
        ).json()
        pending = first["pending"][0]
        assert pending["kind"] == "review_plan"
        second = client.post(
            resume,
            headers=headers,
            json={"approve": True, "plan": ["calculate"], "approval_id": pending["approval_id"]},
        ).json()
        goal_pending = next(item for item in second["pending"] if item["kind"] == "save_goal")
        client.post(resume, headers=headers, json={"approve": True, "approval_id": goal_pending["approval_id"]})

        progress = client.get("/training/goal", headers=headers).json()
        assert progress["goal"] is None
        assert progress["note"] == "复盘回城"
        assert "AI 训练备注：复盘回城" in client.post(
            review, headers=headers, json={"question": "我的补刀训练进度怎么样？"}
        ).json()["answer"]
