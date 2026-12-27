"""Fixed internal tenant identities.

Tenant selection must come from trusted server-side application context.
Never accept these IDs from an untrusted client request.
"""

DEV_COMPANY_ID = "00000000-0000-4000-8000-000000000001"
DEV_COMPANY_SLUG = "development"
DEV_COMPANY_NAME = "Development Workspace"

EVAL_COMPANY_ID = "00000000-0000-4000-8000-000000000002"
EVAL_COMPANY_SLUG = "evaluation"
EVAL_COMPANY_NAME = "Evaluation Workspace"
