import ast
import operator
from decimal import Decimal, DecimalException, localcontext

from pydantic import BaseModel, ConfigDict, Field

from lol_agent.core.tool import Tool


BINARY_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
MAX_MAGNITUDE = Decimal("1e100")


class CalculatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    expression: str = Field(min_length=1, max_length=160, description="如 (1287 - 410) / 5")


def evaluate_expression(expression: str) -> Decimal:
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ValueError

    def evaluate(node) -> Decimal:
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            result = Decimal(ast.get_source_segment(expression, node))
        elif isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
            result = UNARY_OPERATORS[type(node.op)](evaluate(node.operand))
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPERATORS:
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and (right != right.to_integral_value() or abs(right) > 32):
                raise ValueError
            result = BINARY_OPERATORS[type(node.op)](left, right)
        else:
            raise ValueError
        if not result.is_finite() or abs(result) > MAX_MAGNITUDE:
            raise ValueError
        return result

    with localcontext() as context:
        context.prec = 28
        return evaluate(tree.body)


class CalculatorTool(Tool):
    name: str = "calculate"
    description: str = "计算四则运算、取余和整数幂。只接收纯数学表达式。"
    args_schema: type[BaseModel] = CalculatorInput

    def _run(self, expression: str) -> dict:
        try:
            value = evaluate_expression(expression)
        except (SyntaxError, ValueError, DecimalException):
            return {"code": "invalid_expression", "error": "表达式无法计算。请检查运算符、数值范围和除数。"}
        result = str(value)
        return {"result": result, "text": f"{expression} = {result}", "source": "calculator"}
