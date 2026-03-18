"""
Entry point for the PF Front Desk Copilot.

Usage:
  python3 run_copilot.py

Prerequisites:
  1. Portal running:  cd portal && python3 app.py
  2. .env configured: AWS credentials + region
  3. Microphone + speakers available
"""
import sys
import requests

def check_portal():
    try:
        requests.get("http://localhost:5050/search", timeout=3)
    except Exception:
        print("Error: Portal not running.")
        print("  Start it first: cd portal && python3 app.py")
        sys.exit(1)

if __name__ == "__main__":
    check_portal()
    from copilot.orchestrator import main
    main()
