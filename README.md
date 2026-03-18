# Front Desk Copilot

A voice-driven AI copilot for front-desk staff, built on **AWS Nova Sonic** (voice I/O + intent) and **AWS Nova Act** (browser automation). Staff speak naturally to the copilot while it handles member lookups, freezes, billing updates, and notes in the background — keeping staff focused on the member in front of them.

---

## Architecture

```
Staff voice  →  Nova Sonic (STT + intent)  →  tool call
Tool call    →  Nova Act (portal browser)  →  result
Result       →  Nova Sonic (TTS)           →  staff hears confirmation
```

| Component | Technology | Role |
|-----------|-----------|------|
| Voice I/O + intent | Amazon Nova Sonic (Bedrock bidirectional stream) | Transcribes staff speech, selects tools, speaks confirmations |
| Portal automation | Amazon Nova Act | Vision-based browser automation against the member portal |
| Member portal | Flask (simulated member portal) | In-memory member database with a full membership management UI |

---

## Features

**Voice commands supported:**
- Look up a member by name
- Freeze / unfreeze membership (with date range and reason)
- Update payment method
- Check guest pass usage
- Compare and change membership plan
- Update email or phone number
- Add account notes

**Portal UI:**
- Member search (name, phone, email, account last-4)
- Active Members and Frozen Members quick lists
- Per-member tabs: Overview, Billing, Freeze, Plan, Guest Passes, Notes
- Real-time Copilot Debug pane showing live tool calls, results, and Sonic speech

---

## Project Structure

```
AWS-Nova-Copilot/
├── copilot/
│   ├── orchestrator.py     # Nova Sonic ↔ Nova Act wiring, audio I/O, tool dispatch
│   └── actions.py          # 9 portal automation functions (Nova Act)
├── portal/
│   ├── app.py              # Flask portal with member CRUD routes
│   ├── data/members.json   # 17 mock members
│   └── templates/          # Jinja2 templates for all portal pages
├── run_copilot.py          # Entry point
├── test_connections.py     # Validates AWS + Nova Act + portal readiness
├── test_actions.py         # Integration tests for all action functions
└── requirements.txt
```

---

## Prerequisites

- Python 3.11+
- AWS account with access to **Amazon Bedrock** (Nova Sonic) and **Nova Act**
- Microphone and speakers (headphones recommended to prevent echo)
- AWS credentials configured in environment

---

## Setup

**1. Clone and install dependencies**

```bash
git clone <your-repo-url>
cd <your-repo-folder>
pip install -r requirements.txt
```

**2. Configure environment**

Create a `.env` file in the project root:

```env
AWS_ACCESS_KEY_ID=your_access_key
AWS_SECRET_ACCESS_KEY=your_secret_key
AWS_DEFAULT_REGION=us-east-1
NOVA_ACT_API_KEY=your_nova_act_key
```

**3. Start the member portal**

```bash
cd portal
python3 app.py
```

Portal runs at [http://localhost:5050](http://localhost:5050).

**4. Run the copilot**

In a separate terminal from the project root:

```bash
python3 run_copilot.py
```

The copilot starts listening. A browser window opens showing the portal — this is the Nova Act automation window. Open the same URL in your own browser to see the Copilot Debug pane update in real time.

Press **Enter** to end the session.

---

## Example Voice Interactions

```
"Look up Name"
→ Searches portal, opens profile, confirms: "Found Name, Classic plan, account ending 3345."

"Freeze his membership from April first through May thirty-first"
→ Navigates to Freeze tab, fills form, confirms: "Done — frozen April first through May thirty-first."

"Add a note that he's traveling for work"
→ Navigates to Notes tab, saves note, confirms: "Note added."

"What's his guest pass status?"
→ Reads guest pass page, responds: "Name is on One — not eligible for guest passes."

"Unfreeze his membership"
→ Clicks Unfreeze, confirms: "Done — membership is active again."
```

---

## Validation

```bash
# Check AWS credentials, Nova Act, and portal connectivity
python3 test_connections.py

# Run all portal action integration tests
python3 test_actions.py
```

---

## Notes

- **Use headphones** when running the copilot. Speakers cause acoustic echo that triggers false barge-in interruptions (Sonic hearing its own voice through the mic).
- The portal runs entirely in-memory. Click **Reset Demo Data** in the portal header to restore the original 17 members.
- The Nova Act browser window must remain visible and unobscured — it uses vision-based automation.
- This project is for demo and reference only; see `LICENSE` for restrictions on use.
