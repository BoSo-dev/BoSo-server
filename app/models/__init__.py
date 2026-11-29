"""Register domain models with the shared Alembic metadata."""

from app.modules.auth.models import AuthSession, RefreshToken, User
from app.modules.chat.models import ChatConversation, ChatTurn
from app.modules.notifications.models import Notification
from app.modules.policies.models import (
    Policy,
    PolicyAction,
    PolicyAnalysisRun,
    PolicyCandidate,
    PolicyCollectionState,
    PolicyReview,
    PolicySource,
    PolicyVersion,
)
from app.modules.policies.scheduler_models import PolicyAutomationRun
from app.modules.todos.models import UserTodo
from app.modules.users.models import UserProfile, UserTransportCard, UserTransportMode

__all__ = [
    "AuthSession",
    "ChatConversation",
    "ChatTurn",
    "Notification",
    "Policy",
    "PolicyAutomationRun",
    "PolicyAction",
    "PolicyAnalysisRun",
    "PolicyCandidate",
    "PolicyCollectionState",
    "PolicyReview",
    "PolicySource",
    "PolicyVersion",
    "RefreshToken",
    "User",
    "UserTodo",
    "UserProfile",
    "UserTransportCard",
    "UserTransportMode",
]
