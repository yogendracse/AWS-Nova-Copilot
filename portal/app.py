import collections
import copy
import itertools
import json
from datetime import datetime
from pathlib import Path

from flask import Flask, redirect, render_template, request, url_for

app = Flask(__name__)
app.secret_key = "pf-copilot-poc-secret"

# ---------------------------------------------------------------------------
# Copilot debug event log (in-memory ring buffer)
# ---------------------------------------------------------------------------
_event_id = itertools.count(1)
_events: collections.deque = collections.deque(maxlen=200)

DATA_FILE = Path(__file__).parent / "data" / "members.json"

with open(DATA_FILE) as f:
    _RAW = json.load(f)

# In-memory store — reset on startup or via /reset
members_db: dict[str, dict] = {}


def _load():
    global members_db
    members_db = {m["id"]: copy.deepcopy(m) for m in _RAW["members"]}


_load()


def _search(query: str) -> list[dict]:
    q = query.lower().strip()
    results = []
    for m in members_db.values():
        if (
            q in m["name"].lower()
            or q in m["account_last4"]
            or q in m.get("phone", "").replace("-", "")
            or q in m.get("email", "").lower()
        ):
            results.append(m)
    return sorted(results, key=lambda x: x["name"])


def _get(member_id: str):
    return members_db.get(member_id)


def _log(member: dict, action: str):
    member["interaction_history"].insert(
        0, {"timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"), "action": action}
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return redirect(url_for("search"))


@app.route("/search")
def search():
    query = request.args.get("q", "").strip()
    results = _search(query) if query else []
    return render_template("search.html", query=query, results=results)


@app.route("/member/<member_id>")
def member_profile(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    success = request.args.get("success")
    return render_template("member/profile.html", member=member, active_tab="overview", success=success)


@app.route("/member/<member_id>/profile", methods=["POST"])
def update_profile(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    field = request.form.get("field")
    value = request.form.get("value", "").strip()
    if field in ("email", "phone") and value:
        old = member.get(field, "")
        member[field] = value
        _log(member, f"{field.capitalize()} updated from {old} to {value}")
    return redirect(url_for("member_profile", member_id=member_id, success=f"{field.capitalize()} updated successfully"))


@app.route("/member/<member_id>/billing")
def member_billing(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    return render_template("member/billing.html", member=member, active_tab="billing", success=request.args.get("success"))


@app.route("/member/<member_id>/billing", methods=["POST"])
def update_payment(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    card_type = request.form.get("card_type", "").strip()
    card_last4 = request.form.get("card_last4", "").strip()
    card_expiry = request.form.get("card_expiry", "").strip()
    member["billing"]["card_type"] = card_type
    member["billing"]["card_last4"] = card_last4
    member["billing"]["card_expiry"] = card_expiry
    _log(member, f"Payment method updated to {card_type} ending {card_last4}")
    msg = f"Payment method updated to {card_type} ending {card_last4}, exp {card_expiry}"
    return redirect(url_for("member_billing", member_id=member_id, success=msg))


@app.route("/member/<member_id>/freeze")
def member_freeze(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    return render_template("member/freeze.html", member=member, active_tab="freeze", success=request.args.get("success"))


@app.route("/member/<member_id>/freeze", methods=["POST"])
def update_freeze(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    action = request.form.get("action")
    if action == "freeze":
        start = request.form.get("start_date", "")
        end = request.form.get("end_date", "")
        reason = request.form.get("reason", "Member request")
        member["freeze"] = {"is_frozen": True, "freeze_start": start, "freeze_end": end, "reason": reason}
        member["status"] = "frozen"
        msg = f"Membership frozen from {start} through {end}"
        _log(member, f"{msg} — {reason}")
        return redirect(url_for("member_freeze", member_id=member_id, success=msg))
    elif action == "unfreeze":
        member["freeze"] = {"is_frozen": False, "freeze_start": None, "freeze_end": None, "reason": None}
        member["status"] = "active"
        _log(member, "Membership unfrozen")
        return redirect(url_for("member_freeze", member_id=member_id, success="Membership unfrozen — billing resumed"))
    return redirect(url_for("member_freeze", member_id=member_id))


@app.route("/member/<member_id>/plan")
def member_plan(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    return render_template("member/plan.html", member=member, active_tab="plan", success=request.args.get("success"))


@app.route("/member/<member_id>/plan", methods=["POST"])
def update_plan(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    new_plan = request.form.get("plan")
    old_plan = member["plan"]
    if new_plan == "Classic":
        member["plan"] = "Classic"
        member["monthly_dues"] = 10.00
        member["guest_passes"]["eligible"] = False
    elif new_plan == "Black Card":
        member["plan"] = "Black Card"
        member["monthly_dues"] = 24.99
        member["guest_passes"]["eligible"] = True
    else:
        return redirect(url_for("member_plan", member_id=member_id))
    _log(member, f"Plan changed from {old_plan} to {new_plan}")
    return redirect(url_for("member_plan", member_id=member_id, success=f"Plan updated to {new_plan} — ${ member['monthly_dues']:.2f}/mo"))


@app.route("/member/<member_id>/guests")
def member_guests(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    return render_template("member/guests.html", member=member, active_tab="guests")


@app.route("/member/<member_id>/notes")
def member_notes(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    return render_template("member/notes.html", member=member, active_tab="notes", success=request.args.get("success"))


@app.route("/member/<member_id>/notes", methods=["POST"])
def add_note(member_id):
    member = _get(member_id)
    if not member:
        return "Member not found", 404
    text = request.form.get("note", "").strip()
    if text:
        member["notes"].insert(0, {"timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"), "text": text})
        _log(member, "Note added")
    return redirect(url_for("member_notes", member_id=member_id, success="Note saved"))


@app.route("/members/active")
def members_active():
    members = sorted(
        [m for m in members_db.values() if m["status"] == "active"],
        key=lambda x: x["name"],
    )
    return render_template("search.html", query=None, results=members, list_title="Active Members")


@app.route("/members/frozen")
def members_frozen():
    members = sorted(
        [m for m in members_db.values() if m["status"] == "frozen"],
        key=lambda x: x["name"],
    )
    return render_template("search.html", query=None, results=members, list_title="Frozen Members")


@app.route("/reset")
def reset():
    _load()
    return redirect(url_for("search"))


# ---------------------------------------------------------------------------
# Copilot debug pane endpoints
# ---------------------------------------------------------------------------

@app.route("/copilot/log", methods=["POST"])
def copilot_log():
    data = request.get_json(force=True, silent=True) or {}
    _events.append({
        "id": next(_event_id),
        "ts": datetime.now().strftime("%H:%M:%S"),
        "type": data.get("type", "info"),
        "text": str(data.get("text", "")),
    })
    return {"ok": True}


@app.route("/copilot/events")
def copilot_events():
    since = int(request.args.get("since", 0))
    return {"events": [e for e in _events if e["id"] > since]}


@app.route("/copilot/clear", methods=["POST"])
def copilot_clear():
    _events.clear()
    return {"ok": True}


if __name__ == "__main__":
    app.run(debug=True, port=5050)
