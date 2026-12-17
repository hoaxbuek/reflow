from abc import ABC, abstractmethod
from typing import Generic, TypeVar


Request = TypeVar("Request", contravariant=True)
Result = TypeVar("Result", covariant=True)


class Agent(ABC, Generic[Request, Result]):
    """Run a request in a user-scoped session."""

    @abstractmethod
    def run(self, user: str, session: str, request: Request) -> Result:
        raise NotImplementedError
