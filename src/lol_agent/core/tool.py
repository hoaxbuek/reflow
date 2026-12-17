from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from typing import Any

from langchain_core.tools import BaseTool


class Tool(BaseTool, ABC):
    """Base class for tools that can also be bound directly to a LangChain model."""

    @abstractmethod
    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError


class ToolArgumentsError(ValueError):
    pass


class ToolRegistry(Mapping[str, BaseTool]):
    def __init__(self, *tools: BaseTool):
        self._tools: dict[str, BaseTool] = {}
        for tool in tools:
            self.register(tool)

    def register(self, tool: BaseTool) -> None:
        if not isinstance(tool, BaseTool):
            raise TypeError("注册项必须是 LangChain 工具")
        if tool.name in self:
            raise ValueError(f"工具已注册：{tool.name}")
        self._tools[tool.name] = tool

    def __getitem__(self, name: str) -> BaseTool:
        return self._tools[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._tools)

    def __len__(self) -> int:
        return len(self._tools)

    def describe(self) -> list[dict]:
        return [{"name": tool.name, "description": tool.description,
                 "parameters": tool.get_input_schema().model_json_schema()}
                for tool in self.values()]

    def validate_arguments(self, name: str, arguments: dict) -> None:
        schema = self[name].get_input_schema()
        if not isinstance(arguments, dict) or arguments.keys() - schema.model_fields.keys():
            raise ToolArgumentsError("工具参数格式无效或包含未知字段")
        schema.model_validate(arguments)

    def invoke(self, name: str, arguments: dict) -> Any:
        self.validate_arguments(name, arguments)
        return self[name].invoke(arguments)
