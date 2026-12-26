class AgentError(RuntimeError):
    """המודל לא החזיר תוצאה שאפשר להשתמש בה."""


class BudgetError(AgentError):
    """הגענו לתקרת ההוצאה."""
