"""Authorization decisions independent of the model and database transport."""
from .domain import Context, Intent


def may_read(ctx: Context, site: str) -> bool:
    return site in ctx.allowed_sites


def write_decision(ctx: Context, site: str, intent: Intent) -> str:
    if not ctx.can_write or not may_read(ctx, site):
        return "denied"
    approval = ctx.approval
    if (
        approval is None
        or approval.actor_id != ctx.actor_id
        or approval.operation_id != ctx.operation_id
        or approval.expires_at <= ctx.now
        or approval.intent_hash != intent.fingerprint()
    ):
        return "approval_required"
    return "ok"
