"""
Connection tests for Nova Sonic (Bedrock) and Nova Act.
Run: python test_connections.py
"""
import os
import sys

# Load .env if present
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def test_bedrock() -> bool:
    """Verify AWS credentials and Bedrock access; check Nova Sonic availability."""
    print("\n── Bedrock / Nova Sonic ─────────────────────────────")
    try:
        import boto3
        from botocore.exceptions import ClientError, NoCredentialsError
    except ImportError:
        print("  ✗ boto3 not installed — run: pip install boto3")
        return False

    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    print(f"  Region: {region}")

    # 1. Basic credential check
    try:
        sts = boto3.client("sts", region_name=region)
        identity = sts.get_caller_identity()
        print(f"  ✓ AWS credentials valid")
        print(f"    Account: {identity['Account']}")
        print(f"    ARN:     {identity['Arn']}")
    except NoCredentialsError:
        print("  ✗ No AWS credentials found.")
        print("    Run: aws configure")
        print("    Or set AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY in .env")
        return False
    except ClientError as e:
        print(f"  ✗ Credential error: {e}")
        return False

    # 2. Bedrock model access
    try:
        bedrock = boto3.client("bedrock", region_name=region)
        resp = bedrock.list_foundation_models(byProvider="Amazon")
        all_models = [m["modelId"] for m in resp["modelSummaries"]]
        sonic_models = [m for m in all_models if "sonic" in m.lower()]

        print(f"  ✓ Bedrock API reachable ({len(all_models)} Amazon models)")
        if sonic_models:
            print(f"  ✓ Nova Sonic model(s) found:")
            for m in sonic_models:
                print(f"    • {m}")
        else:
            print("  ⚠ No Nova Sonic models listed — you may need to enable model access.")
            print("    Console → Bedrock → Model access → Enable 'Amazon Nova Sonic'")
        return True
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code == "AccessDeniedException":
            print("  ✗ Bedrock access denied — ensure your IAM role has:")
            print("    bedrock:ListFoundationModels and bedrock:InvokeModel permissions")
        else:
            print(f"  ✗ Bedrock error: {e}")
        return False


def test_nova_act() -> bool:
    """Verify Nova Act SDK installation and IAM auth via Workflow."""
    print("\n── Nova Act ─────────────────────────────────────────")
    try:
        from nova_act import NovaAct, Workflow
    except ImportError:
        print("  ✗ nova-act not installed — run: pip install nova-act")
        return False

    print("  Auth mode: IAM (Workflow)")
    region = os.getenv("AWS_DEFAULT_REGION", "us-east-1")

    try:
        with Workflow(
            workflow_definition_name="pf-copilot",
            model_id="nova-act-latest",
            boto_session_kwargs={"region_name": region},
        ) as workflow:
            print("  ✓ Workflow session created")
            with NovaAct(
                starting_page="about:blank",
                workflow=workflow,
                headless=True,
            ) as nova:
                print("  ✓ Nova Act browser session started")
        print("  ✓ Nova Act session closed cleanly")
        return True
    except Exception as e:
        print(f"  ✗ Nova Act error: {e}")
        err = str(e).lower()
        if "accessdenied" in err or "not authorized" in err:
            print("    IAM permissions missing — ensure NovaActWorkflowPolicy is attached")
        elif "workflow" in err and "not found" in err:
            print("    Workflow 'pf-copilot' not found — run: act workflow create --name pf-copilot")
        return False


def test_portal_reachable() -> bool:
    """Check if the simulated portal is running on localhost:5050."""
    print("\n── Simulated Portal ─────────────────────────────────")
    try:
        import urllib.request
        urllib.request.urlopen("http://localhost:5050/search", timeout=3)
        print("  ✓ Portal is running at http://localhost:5050")
        return True
    except Exception:
        print("  ⚠ Portal not running — start it with:")
        print("    cd portal && python app.py")
        return False


if __name__ == "__main__":
    print("╔══════════════════════════════════════════════════════╗")
    print("║   Planet Fitness Front Desk Copilot — Connection Test ║")
    print("╚══════════════════════════════════════════════════════╝")

    bedrock_ok = test_bedrock()
    nova_act_ok = test_nova_act()
    portal_ok = test_portal_reachable()

    print("\n── Summary ──────────────────────────────────────────")
    print(f"  Bedrock / Nova Sonic : {'✓ OK' if bedrock_ok else '✗ FAIL'}")
    print(f"  Nova Act             : {'✓ OK' if nova_act_ok else '✗ FAIL'}")
    print(f"  Simulated Portal     : {'✓ OK' if portal_ok else '⚠ Not running'}")
    print()

    if bedrock_ok and nova_act_ok and portal_ok:
        print("  All systems go. Ready to build the copilot.")
    else:
        print("  Fix the issues above, then re-run this script.")
        sys.exit(1)
