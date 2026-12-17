/*
 * AI 教练的可选语音能力：浏览器语音识别填入并发送问题（复用现有 sendMessage → /review/stream），
 * 以及浏览器语音合成朗读回答。不支持时禁用按钮并用中英文状态说明，不依赖后端接口。
 */
(() => {
  'use strict';

  const R = window.Reflow;
  const $ = id => document.getElementById(id);
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  const synth = ('speechSynthesis' in window && window.speechSynthesis) || null;
  const Utterance = typeof window.SpeechSynthesisUtterance === 'function'
    ? window.SpeechSynthesisUtterance : null;
  const speechSupported = Boolean(Recognition);
  const ttsSupported = Boolean(synth && Utterance);

  const TEXT = {
    idle: '语音为可选项 / Voice is optional',
    unsupportedAll: '当前浏览器不支持语音识别或朗读，请使用文字输入 / Voice unavailable — please type instead',
    unsupportedAsk: '当前浏览器不支持语音识别，请使用文字输入 / Speech recognition unavailable in this browser',
    unsupportedTts: '当前浏览器不支持语音朗读 / Speech synthesis unavailable in this browser',
    listening: '正在聆听，请说出问题… / Listening…',
    heard: '已识别，正在发送… / Heard you — sending…',
    retry: '没有听清，请再试一次 / Didn\'t catch that — please try again',
    denied: '麦克风权限被拒绝，请在浏览器中允许后重试 / Microphone permission denied',
    noSpeech: '没有检测到语音，请靠近麦克风重试 / No speech detected — please try again',
    aborted: '已停止聆听 / Listening stopped',
    sent: '已交给复盘流程处理 / Sent to the review flow',
    ttsOn: '朗读已开启，回答会自动播放 / Read aloud on — answers will be spoken',
    ttsOff: '朗读已关闭 / Read aloud off',
    sending: '正在分析中，请稍候再试 / Analysis in progress — please wait',
    readOnly: '只读分享不支持语音提问，仍可使用朗读 / Read-only share: voice ask is off, read aloud still works',
    askLabel: '语音提问 / Voice',
    askListeningLabel: '停止聆听 / Stop listening',
    askUnavailableLabel: '语音提问不可用 / Voice n/a',
    ttsLabel: '朗读回答 / Read aloud',
    ttsUnavailableLabel: '朗读不可用 / Read aloud n/a'
  };
  const ERROR_TEXT = {
    'not-allowed': TEXT.denied,
    'service-not-allowed': TEXT.denied,
    'no-speech': TEXT.noSpeech,
    'audio-capture': '未检测到麦克风 / No microphone detected',
    network: '语音识别网络不可用 / Speech recognition network unavailable',
    aborted: TEXT.aborted
  };

  const askButton = $('voiceAskButton');
  const askLabel = $('voiceAskLabel');
  const ttsButton = $('ttsToggle');
  const ttsLabel = $('ttsToggleLabel');
  const statusNode = $('voiceStatus');
  const chatInput = $('chatInput');

  let listening = false;
  let recognition = null;
  let baseText = '';
  let ttsEnabled = false;

  function setStatus(text) {
    if (statusNode) statusNode.textContent = text;
  }

  function setAskVisual(active) {
    if (!askButton) return;
    askButton.setAttribute('aria-pressed', String(active));
    askButton.classList.toggle('is-listening', Boolean(active));
    if (askLabel) askLabel.textContent = active ? TEXT.askListeningLabel : TEXT.askLabel;
  }

  function syncAvailability() {
    if (!askButton) return;
    const blocked = Boolean(chatInput?.disabled || R.state?.readOnly);
    askButton.disabled = !speechSupported || blocked;
    if (!speechSupported) {
      askLabel.textContent = TEXT.askUnavailableLabel;
      askButton.title = TEXT.unsupportedAsk;
    } else if (blocked) {
      askButton.title = TEXT.readOnly;
    } else {
      askButton.title = TEXT.askLabel;
    }
    if (ttsButton) {
      ttsButton.disabled = !ttsSupported;
      ttsButton.setAttribute('aria-pressed', String(ttsEnabled));
      ttsButton.classList.toggle('is-active', ttsEnabled);
      if (!ttsSupported) {
        ttsLabel.textContent = TEXT.ttsUnavailableLabel;
        ttsButton.title = TEXT.unsupportedTts;
      } else {
        ttsLabel.textContent = TEXT.ttsLabel;
        ttsButton.title = TEXT.ttsLabel;
      }
    }
  }

  function syncInitialStatus() {
    if (!speechSupported && !ttsSupported) setStatus(TEXT.unsupportedAll);
    else if (!speechSupported) setStatus(TEXT.unsupportedAsk);
    else if (!ttsSupported) setStatus(TEXT.unsupportedTts);
    else setStatus(TEXT.idle);
  }

  function stopListening() {
    if (!recognition) return;
    try {
      recognition.stop();
    } catch {
      /* 浏览器可能已结束识别。 */
    }
  }

  function startListening() {
    if (!speechSupported) {
      setStatus(TEXT.unsupportedAsk);
      return;
    }
    if (R.state?.readOnly || chatInput?.disabled) {
      setStatus(TEXT.readOnly);
      return;
    }
    if (R.state?.sending) {
      setStatus(TEXT.sending);
      return;
    }
    if (listening) {
      stopListening();
      return;
    }
    let instance;
    try {
      instance = new Recognition();
    } catch {
      setStatus(TEXT.unsupportedAsk);
      return;
    }
    recognition = instance;
    baseText = chatInput.value.trim();
    let finalText = '';
    let failed = false;
    instance.lang = document.documentElement.lang || navigator.language || 'zh-CN';
    instance.interimResults = true;
    instance.continuous = false;
    instance.maxAlternatives = 1;

    instance.onstart = () => {
      listening = true;
      setAskVisual(true);
      setStatus(TEXT.listening);
    };
    instance.onresult = event => {
      let interim = '';
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        const transcript = result[0]?.transcript || '';
        if (result.isFinal) finalText = `${finalText} ${transcript}`.trim();
        else interim += transcript;
      }
      const spoken = `${finalText} ${interim}`.trim();
      if (!spoken) return;
      chatInput.value = [baseText, spoken].filter(Boolean).join(' ');
      chatInput.dispatchEvent(new Event('input', { bubbles: true }));
    };
    instance.onerror = event => {
      failed = true;
      setStatus(ERROR_TEXT[event.error] || `语音识别失败 / Speech error: ${event.error || 'unknown'}`);
    };
    instance.onend = () => {
      listening = false;
      recognition = null;
      setAskVisual(false);
      syncAvailability();
      if (failed) return;
      const text = chatInput.value.trim();
      if (!text || text === baseText) {
        setStatus(TEXT.retry);
        return;
      }
      setStatus(TEXT.heard);
      if (typeof R.sendMessage === 'function') {
        R.sendMessage(text);
        setStatus(TEXT.sent);
      } else {
        $('chatForm')?.requestSubmit?.();
      }
    };
    try {
      instance.start();
    } catch {
      listening = false;
      recognition = null;
      setAskVisual(false);
      setStatus(TEXT.unsupportedAsk);
    }
  }

  function setTts(enabled) {
    if (!ttsSupported) {
      setStatus(TEXT.unsupportedTts);
      return;
    }
    ttsEnabled = Boolean(enabled);
    if (ttsButton) {
      ttsButton.setAttribute('aria-pressed', String(ttsEnabled));
      ttsButton.classList.toggle('is-active', ttsEnabled);
    }
    if (!ttsEnabled) {
      try {
        synth.cancel();
      } catch {
        /* 忽略浏览器取消朗读异常。 */
      }
    }
    setStatus(ttsEnabled ? TEXT.ttsOn : TEXT.ttsOff);
  }

  function speakAnswer(answer) {
    if (!ttsSupported || !ttsEnabled) return;
    const spoken = String(answer || '')
      .replace(/\[([^[\]\n]+)\]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    if (!spoken) return;
    try {
      synth.cancel();
      const utterance = new Utterance(spoken);
      utterance.lang = document.documentElement.lang || 'zh-CN';
      utterance.rate = 1;
      utterance.pitch = 1;
      const voices = typeof synth.getVoices === 'function' ? synth.getVoices() : [];
      const prefix = utterance.lang.toLowerCase().slice(0, 2);
      const voice = voices.find(item => typeof item.lang === 'string'
        && item.lang.toLowerCase().startsWith(prefix));
      if (voice) utterance.voice = voice;
      utterance.onerror = () => {};
      synth.speak(utterance);
    } catch {
      /* 朗读是可选增强，失败时保持静默。 */
    }
  }

  askButton?.addEventListener('click', startListening);
  ttsButton?.addEventListener('click', () => setTts(!ttsEnabled));
  document.addEventListener('reflow-chat-state', () => {
    syncAvailability();
    if (chatInput?.disabled) setStatus(TEXT.readOnly);
    else if (statusNode?.textContent === TEXT.readOnly) setStatus(TEXT.idle);
  });
  document.addEventListener('reflow-match-change', syncAvailability);
  document.addEventListener('reflow-agent-token-change', syncAvailability);
  window.addEventListener('pagehide', () => {
    try { synth?.cancel?.(); } catch { /* ignore */ }
  });

  R.speakAnswer = speakAnswer;
  R.voice = {
    speechSupported,
    ttsSupported,
    text: TEXT,
    isListening: () => listening,
    ttsEnabled: () => ttsEnabled,
    startListening,
    stopListening,
    setTts,
    speakAnswer
  };

  syncAvailability();
  syncInitialStatus();
  if (chatInput?.disabled) setStatus(TEXT.readOnly);
})();
