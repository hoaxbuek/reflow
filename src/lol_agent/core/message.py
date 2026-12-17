from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage


Message = BaseMessage


def model_messages(instructions: str, content: str | list[str | dict]) -> list[Message]:
    return [SystemMessage(content=instructions), HumanMessage(content=content)]


def message_text(message: Message) -> str:
    if isinstance(message.content, str):
        return message.content
    return "".join(
        block if isinstance(block, str) else block["text"]
        for block in message.content
        if isinstance(block, str) or (
            isinstance(block, dict) and block.get("type", "text") in {"text", "output_text"}
            and isinstance(block.get("text"), str)
        )
    )
