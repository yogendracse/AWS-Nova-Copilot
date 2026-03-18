"""
Nova Act browser action library — PF Front Desk Copilot.

Each action function accepts a live `NovaAct` instance and performs one
portal operation. The caller (orchestrator) owns the session lifecycle.

Actions map to the POC requirements:
  A1  search_member
  A2  read_profile
  A3  freeze_membership
  A4  update_payment
  A5  check_guest_passes
  A6  get_plan_comparison  (read-only — report price before committing)
  A6b confirm_plan_change  (execute after staff says "yes")
  A7  update_profile_field
  A8  add_note
"""

import os
from typing import Optional

from nova_act import NovaAct, Workflow
from pydantic import BaseModel

PORTAL_URL = os.getenv("PORTAL_URL", "http://localhost:5050")
WORKFLOW_NAME = "pf-copilot"
REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")


# ---------------------------------------------------------------------------
# Schema models — structured extraction from portal pages
# ---------------------------------------------------------------------------

class MemberSearchResult(BaseModel):
    found: bool
    member_id: Optional[str] = None   # e.g. "PF-3345"
    name: Optional[str] = None
    plan: Optional[str] = None
    status: Optional[str] = None
    account_last4: Optional[str] = None
    ambiguous: bool = False            # True when multiple results returned


class MemberProfile(BaseModel):
    name: str
    plan: str
    status: str
    account_last4: str
    email: str
    phone: str
    join_date: str
    monthly_dues: str


class FreezeStatus(BaseModel):
    is_frozen: bool
    freeze_start: Optional[str] = None
    freeze_end: Optional[str] = None
    reason: Optional[str] = None
    confirmation_message: Optional[str] = None


class PaymentInfo(BaseModel):
    card_type: str
    card_last4: str
    card_expiry: str
    next_billing_date: Optional[str] = None
    confirmation_message: Optional[str] = None


class GuestPassInfo(BaseModel):
    eligible: bool
    used_this_cycle: int
    status_message: str   # human-readable summary for Sonic to speak


class PlanComparison(BaseModel):
    current_plan: str
    current_price: str
    new_plan: str
    new_price: str
    annual_fee_applies: bool
    summary: str          # full sentence for Sonic to speak before confirming


class ActionResult(BaseModel):
    success: bool
    message: str          # confirmation sentence Sonic will speak to staff


# ---------------------------------------------------------------------------
# Session factory
# ---------------------------------------------------------------------------

def create_workflow() -> Workflow:
    """Build a Workflow object using IAM credentials from the environment."""
    return Workflow(
        workflow_definition_name=WORKFLOW_NAME,
        model_id="nova-act-latest",
        boto_session_kwargs={"region_name": REGION},
    )


# Default NovaAct kwargs for local portal (http, no SSL)
NOVA_ACT_DEFAULTS = {
    "ignore_https_errors": True,
    "headless": False,
}


# ---------------------------------------------------------------------------
# A1 — search_member
# ---------------------------------------------------------------------------

def search_member(nova: NovaAct, query: str) -> MemberSearchResult:
    """
    Navigate to member search, enter query, click the correct result.
    Query can be a full/partial name or account last-4.
    After a successful search the browser lands on the member's profile page.
    """
    nova.act(f'Go to {PORTAL_URL}/search')
    nova.act(
        f'Type "{query}" into the search input field and click the Search button.'
    )
    result = nova.act(
        "Look at the search results table. "
        "If there is exactly one result, click its Open button. "
        "If there are multiple results, click the Open button for the best match. "
        "Extract the member_id from the URL after clicking (format: PF-XXXX). "
        "Set found=true if a result was opened, found=false if no results appeared. "
        "Set ambiguous=true if multiple results were shown.",
        schema=MemberSearchResult.model_json_schema(),
    )
    return MemberSearchResult(**result.parsed_response)


# ---------------------------------------------------------------------------
# A2 — read_profile
# ---------------------------------------------------------------------------

def read_profile(nova: NovaAct, member_id: str) -> MemberProfile:
    """Navigate to member profile and return structured member data."""
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}')
    result = nova.act(
        "Read all the member details shown on this page: "
        "name, plan, status, account number (last 4), email, phone, join date, monthly dues.",
        schema=MemberProfile.model_json_schema(),
    )
    return MemberProfile(**result.parsed_response)


# ---------------------------------------------------------------------------
# A3 — freeze_membership
# ---------------------------------------------------------------------------

def freeze_membership(
    nova: NovaAct,
    member_id: str,
    start_date: str,
    end_date: str,
    reason: str = "Member request",
) -> FreezeStatus:
    """
    Navigate to the Freeze tab, fill in dates and reason, confirm.
    Dates should be in YYYY-MM-DD format.
    """
    nova.act(
        f'Go to {PORTAL_URL}/member/{member_id}/freeze. '
        f'You will land on the Freeze tab of the member profile — this is correct. '
        f'If the membership is already frozen, click "Unfreeze Membership" first to clear it. '
        f'Then set the freeze start date field to "{start_date}", '
        f'set the freeze end date field to "{end_date}", '
        f'select "{reason}" from the reason dropdown, '
        f'and click the "Confirm Freeze" button.'
    )
    result = nova.act(
        "Read the success message or freeze status now shown on the page.",
        schema=FreezeStatus.model_json_schema(),
    )
    return FreezeStatus(**result.parsed_response)


def unfreeze_membership(nova: NovaAct, member_id: str) -> ActionResult:
    """Remove an existing freeze."""
    nova.act(
        f'Go to {PORTAL_URL}/member/{member_id}/freeze. '
        f'You will land on the Freeze tab of the member profile — this is correct. '
        f'Click the "Unfreeze Membership" button.'
    )
    result = nova.act(
        "Read the success message confirming the freeze was removed.",
        schema=ActionResult.model_json_schema(),
    )
    return ActionResult(**result.parsed_response)


# ---------------------------------------------------------------------------
# A4 — update_payment
# ---------------------------------------------------------------------------

def update_payment(
    nova: NovaAct,
    member_id: str,
    card_type: str,
    card_last4: str,
    card_expiry: str,
) -> PaymentInfo:
    """
    Navigate to Billing tab, update the payment method form, save.
    card_expiry should be MM/YY format.
    """
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}/billing')
    nova.act(
        f'In the "Update Payment Method" form: '
        f'select "{card_type}" from the card type dropdown, '
        f'clear the last 4 digits field and type "{card_last4}", '
        f'clear the expiration field and type "{card_expiry}", '
        f'then click the "Save Payment Method" button.'
    )
    result = nova.act(
        "Read the payment card display and the success message. "
        "Return the updated card details and next billing date.",
        schema=PaymentInfo.model_json_schema(),
    )
    return PaymentInfo(**result.parsed_response)


# ---------------------------------------------------------------------------
# A5 — check_guest_passes
# ---------------------------------------------------------------------------

def check_guest_passes(nova: NovaAct, member_id: str) -> GuestPassInfo:
    """Navigate to Guest Passes tab and return usage/eligibility."""
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}/guests')
    result = nova.act(
        "Read the guest pass section. "
        "Is this member eligible for guest passes? "
        "How many have they used this billing cycle? "
        "Write a one-sentence status_message a front desk staff member could speak aloud.",
        schema=GuestPassInfo.model_json_schema(),
    )
    return GuestPassInfo(**result.parsed_response)


# ---------------------------------------------------------------------------
# A6 — change_plan (two-step: compare then confirm)
# ---------------------------------------------------------------------------

def get_plan_comparison(nova: NovaAct, member_id: str, new_plan: str) -> PlanComparison:
    """
    Navigate to Plan tab and read the price comparison WITHOUT submitting.
    Returns pricing info so the orchestrator can read it back to staff
    before asking for confirmation.
    """
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}/plan')
    result = nova.act(
        f"Read the plan cards on this page. "
        f"What is the member's current plan and price? "
        f"What would the new price be for '{new_plan}'? "
        f"Does an annual fee apply? "
        f"Write a summary sentence a staff member could read aloud before confirming.",
        schema=PlanComparison.model_json_schema(),
    )
    return PlanComparison(**result.parsed_response)


def confirm_plan_change(nova: NovaAct, member_id: str, new_plan: str) -> ActionResult:
    """Execute the plan change after staff has confirmed verbally."""
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}/plan')
    if new_plan.lower() in ("black card", "blackcard"):
        nova.act('Click the "Confirm Upgrade" button inside the Black Card plan card.')
    else:
        nova.act('Click the "Confirm Downgrade" button inside the Classic plan card.')
    result = nova.act(
        "Read the success message confirming the plan change.",
        schema=ActionResult.model_json_schema(),
    )
    return ActionResult(**result.parsed_response)


# ---------------------------------------------------------------------------
# A7 — update_profile_field
# ---------------------------------------------------------------------------

def update_profile_field(
    nova: NovaAct,
    member_id: str,
    field: str,      # "email" or "phone"
    value: str,
) -> ActionResult:
    """Navigate to Profile tab and update a contact field."""
    nova.act(f'Go to {PORTAL_URL}/member/{member_id}')
    nova.act(
        f'In the "Edit Contact Information" section, '
        f'find the {field} input field, clear it, type "{value}", '
        f'then click the "Save {field.capitalize()}" button.'
    )
    result = nova.act(
        "Read the success message confirming the update.",
        schema=ActionResult.model_json_schema(),
    )
    return ActionResult(**result.parsed_response)


# ---------------------------------------------------------------------------
# A8 — add_note
# ---------------------------------------------------------------------------

def add_note(nova: NovaAct, member_id: str, note_text: str) -> ActionResult:
    """Navigate to Notes tab and save a free-text note."""
    nova.act(
        f'Go to {PORTAL_URL}/member/{member_id}/notes. '
        f'You will land on the Notes tab of the member profile page — this is correct. '
        f'Click the note text area, type "{note_text}", then click the "Save Note" button.'
    )
    result = nova.act(
        "Read the success message confirming the note was saved.",
        schema=ActionResult.model_json_schema(),
    )
    return ActionResult(**result.parsed_response)
