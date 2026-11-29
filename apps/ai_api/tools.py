import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_CEILING, localcontext
from zoneinfo import ZoneInfo

from django.db.models import Q
from django.utils import timezone

from apps.accounts.access import accounts_for_membership
from apps.dashboard.pages import _account_balance
from apps.transactions.access import transactions_for_membership
from apps.transactions.models import Transaction
from apps.workspaces.models import Membership


def _function(name, description, properties=None):
    properties = properties or {}
    return {
        "type": "function",
        "name": name,
        "description": description,
        "strict": True,
        "parameters": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


NUMBER = {"type": "string", "description": "A decimal number, without currency symbols."}
MONTHS = {"type": "integer", "minimum": 1, "maximum": 600}
FINANCIAL_TOOLS = [
    _function("get_user_balance", "Get balances of permitted accounts in the selected workspace."),
    _function("get_transactions", "Get up to 30 recent permitted transactions, without descriptions."),
    _function("analyse_spending", "Summarize permitted spending by category over the last 30 days."),
]
OTHER_TOOLS = [
    _function("calculate_loan", "Calculate a fixed-rate loan payment, excluding fees.", {
        "principal": NUMBER, "annual_rate_percent": NUMBER, "months": MONTHS,
    }),
    _function("create_savings_plan", "Calculate an equal monthly savings contribution.", {
        "target": NUMBER, "current": NUMBER, "months": MONTHS,
    }),
    _function("analyse_portfolio", "Check whether portfolio holdings analysis is available."),
    _function("get_stock_price", "Check whether live stock prices are available."),
    _function("search_financial_news", "Check whether live financial news is available."),
    _function("compare_investments", "Check whether live investment comparisons are available."),
]
FINANCIAL_NAMES = {tool["name"] for tool in FINANCIAL_TOOLS}
UNAVAILABLE_NAMES = {
    "analyse_portfolio", "get_stock_price", "search_financial_news", "compare_investments",
}


def _decimal(value, *, maximum):
    if not isinstance(value, str) or len(value) > 30:
        raise ValueError("Enter a valid decimal amount.")
    try:
        result = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("Enter a valid decimal amount.") from error
    if not result.is_finite() or result < 0 or result > maximum:
        raise ValueError("Amount is outside the supported range.")
    if result and result.adjusted() < -8:
        raise ValueError("Amount has too many decimal places.")
    return result


def _months(value):
    if type(value) is not int or not 1 <= value <= 600:
        raise ValueError("Months must be an integer from 1 to 600.")
    return value


def _financial_membership(user, workspace_id):
    return Membership.objects.select_related("workspace").filter(
        user=user, workspace_id=workspace_id
    ).first()


def execute_tool(name, arguments, *, user, workspace_id, financial_enabled):
    try:
        args = json.loads(arguments)
        if not isinstance(args, dict):
            raise ValueError("Tool arguments must be an object.")
        permitted = {tool["name"]: tool for tool in OTHER_TOOLS}
        if financial_enabled:
            permitted.update({tool["name"]: tool for tool in FINANCIAL_TOOLS})
        if name not in permitted:
            raise ValueError("This tool is not available.")
        expected = set(permitted[name]["parameters"]["properties"])
        if set(args) != expected:
            raise ValueError("Invalid tool arguments.")

        if name in UNAVAILABLE_NAMES:
            return {"available": False, "reason": "No data provider or holdings are configured."}
        if name in FINANCIAL_NAMES:
            membership = _financial_membership(user, workspace_id)
            if not membership:
                raise ValueError("Workspace access is no longer available.")
            if name == "get_user_balance":
                balances = []
                accounts = list(accounts_for_membership(membership)[:101])
                for account in accounts[:100]:
                    transactions = Transaction.objects.filter(
                        Q(account=account) | Q(destination_account=account)
                    )
                    balances.append({
                        "type": account.get_account_type_display(),
                        "currency": account.currency,
                        "balance": str(_account_balance(account, transactions)),
                    })
                return {"accounts": balances, "limit": 100, "truncated": len(accounts) > 100}
            transactions = transactions_for_membership(membership).select_related(
                "account", "category", "refund_of__category"
            )
            if name == "get_transactions":
                return {
                    "transactions": [
                        {
                            "date": timezone.localtime(
                                item.occurred_at, ZoneInfo(membership.workspace.timezone)
                            ).date().isoformat(),
                            "kind": item.kind,
                            "amount": str(item.amount),
                            "currency": item.account.currency,
                            "category": item.category.name if item.category else None,
                        }
                        for item in transactions[:30]
                    ],
                    "limit": 30,
                }
            cutoff = timezone.now() - timedelta(days=30)
            totals = {}
            items = list(transactions.filter(
                occurred_at__gte=cutoff
            ).filter(Q(kind=Transaction.Kind.EXPENSE) | Q(refund_of__isnull=False))[:5001])
            for item in items[:5000]:
                category = item.refund_of.category if item.refund_of_id else item.category
                label = category.name if category else "Uncategorized"
                amount = -item.amount_in_base if item.refund_of_id else item.amount_in_base
                totals[label] = totals.get(label, Decimal("0")) + amount
            return {
                "period": "last 30 days",
                "currency": membership.workspace.base_currency,
                "categories": {key: str(value) for key, value in totals.items()},
                "truncated": len(items) > 5000,
            }
        months = _months(args["months"])
        if name == "calculate_loan":
            principal = _decimal(args["principal"], maximum=Decimal("1000000000000"))
            rate = _decimal(args["annual_rate_percent"], maximum=Decimal("1000")) / 1200
            with localcontext() as context:
                context.prec = 40
                payment = principal / months if rate == 0 else (
                    principal * rate / (1 - (1 + rate) ** -months)
                )
                total = payment * months
                return {
                    "monthly_payment": str(payment.quantize(Decimal("0.01"))),
                    "total_payment": str(total.quantize(Decimal("0.01"))),
                    "total_interest": str((total - principal).quantize(Decimal("0.01"))),
                    "note": "Estimate excludes fees and assumes a fixed interest rate.",
                }
        target = _decimal(args["target"], maximum=Decimal("1000000000000"))
        current = _decimal(args["current"], maximum=Decimal("1000000000000"))
        return {
            "monthly_contribution": str(
                (max(target - current, Decimal("0")) / months).quantize(
                    Decimal("0.01"), rounding=ROUND_CEILING
                )
            ),
            "note": "Equal contributions; excludes interest, fees and inflation.",
        }
    except (ValueError, json.JSONDecodeError) as error:
        return {"error": str(error)}
