"""Non-interactive HireTrail command line (one command per process).

Every command opens the saved database, does one thing and exits, so a
"restart" is simply running the next command. Use HIRETRAIL_DB to choose
the database file and HIRETRAIL_DATA_DIR to choose the data folder.

Examples
  python hiretrail_ctl.py init
  python hiretrail_ctl.py run-cycle --model offline
  python hiretrail_ctl.py state
  python hiretrail_ctl.py feedback DEMO-001 rejection "Needs cloud experience"
  python hiretrail_ctl.py set-roles "Junior AI Engineer" --reason "New focus"
  python hiretrail_ctl.py approve 3 --note "Looks good"
  python hiretrail_ctl.py execute
  python hiretrail_ctl.py logs
  python hiretrail_ctl.py recall --query "remote Python data roles"
  python hiretrail_ctl.py eval
  python hiretrail_ctl.py mcp-serve
  python hiretrail_ctl.py serve --host 127.0.0.1 --port 8000
"""

import argparse
import json
import sys

from hiretrail.tools.action_executor import execute_approved_actions
from hiretrail.memory.agent_memory import (
    get_agent_traces,
    get_application_kits,
    get_feedback,
    get_pending_actions,
    get_preferences,
    get_review_cycles,
    initialize_agent_memory,
    initialize_preferences,
    record_feedback,
    resolve_pending_action,
    update_preferences,
)
from hiretrail.memory.cv_memory import (
    get_cv_versions,
    initialize_cv_memory,
    register_new_cv_version,
)
from hiretrail.memory.database import get_execution_logs, initialize_db
from hiretrail.tools.reader import read_candidate_profile


def _setup():
    initialize_db()
    initialize_agent_memory()
    initialize_cv_memory()
    profile = read_candidate_profile()
    initialize_preferences(profile)
    return profile["profile_id"], profile


def cmd_init(args):
    pid, _ = _setup()
    print(f"Initialised persistent memory for profile {pid}.")


def cmd_run_cycle(args):
    from hiretrail.agents.workflow import run_review_cycle

    pid, _ = _setup()

    if args.model == "offline":
        from hiretrail.agents.offline_model import offline_decision as decision_function
        print("Model: OFFLINE scripted stand-in (not Gemini).")
    else:
        decision_function = None
        print("Model: Gemini (needs GEMINI_API_KEY in .env).")

    result = run_review_cycle(
        max_jobs=args.max_jobs,
        include_external=args.external,
        decision_function=decision_function,
        use_memory=not args.no_memory,
    )

    if not result.get("success") and "error" in result:
        print("CYCLE FAILED:", result["error"])
        return 1

    print(result["summary"])
    print(
        f"Model calls: {result['model_calls']}; "
        f"model time: {result['model_seconds']}s; "
        f"memory used: {result['use_memory']}"
    )

    for item in result["results"]:
        print(
            f"  {item['job_id']:<8} {item['decision']:<17} "
            f"score={item['score']:<5} {item['role']}"
        )

    for err in result["errors"]:
        print("  ERROR:", err)

    return 0


def cmd_state(args):
    pid, profile = _setup()
    prefs = get_preferences(pid)

    print(f"=== HireTrail state for {pid} ===")
    print("Target roles :", ", ".join(prefs["target_roles"]))
    print("Min score    :", prefs["minimum_match_score"])
    print("Active CV    :", prefs["cv_version"])

    cvs = get_cv_versions(pid)
    print(
        "CV versions  :",
        ", ".join(v["cv_version"] for v in cvs) or "none",
    )

    cycles = get_review_cycles(pid)
    print(f"Review cycles: {len(cycles)}")

    if cycles:
        last = cycles[-1] if cycles[0]["cycle_number"] < cycles[-1][
            "cycle_number"
        ] else cycles[0]
        print(f"  latest #{last['cycle_number']}: {last['summary']}")

    feedback = get_feedback(pid, limit=5)
    print(f"Saved feedback items: {len(get_feedback(pid, limit=500))}")

    for item in feedback:
        print(
            f"  [{item['feedback_type']}] {item['job_id']}: "
            f"{item['feedback_text']}"
        )

    print("\n--- Recommended next actions (all need YOUR approval) ---")
    pending = get_pending_actions(pid, status="pending")

    if not pending:
        print("None pending.")

    for a in pending:
        p = a["payload"]
        print(
            f"#{a['id']} {a['action_type']} -> {p['company']} / "
            f"{p['role']}  (APPROVAL REQUIRED)"
        )
        print("   Why     :", p["reason"])
        print("   Evidence:", "; ".join(p["evidence_used"]))
        print("   Next    :", p["next_step"])
        if "kit_id" in p:
            print(
                "   Kit audit:",
                f"#{p['kit_id']} | critic={p.get('critic_score', 'n/a')}/10 "
                f"({p.get('critic_verdict', 'unknown')}) | "
                f"revisions={p.get('revision_count', 'n/a')}",
            )

    approved = get_pending_actions(pid, status="approved")

    if approved:
        print(
            "\nApproved, waiting to execute:",
            ", ".join(f"#{a['id']}" for a in approved),
        )

    return 0


def cmd_feedback(args):
    pid, _ = _setup()
    fid = record_feedback(pid, args.job_id, args.type, args.text)
    print(f"Saved feedback #{fid} for {args.job_id}.")


def cmd_set_roles(args):
    pid, _ = _setup()
    new = update_preferences(
        pid, target_roles=args.roles, reason=args.reason
    )
    print("Target roles are now:", ", ".join(new["target_roles"]))


def cmd_add_cv(args):
    pid, _ = _setup()
    result = register_new_cv_version(
        pid, args.version, args.skills, args.summary
    )
    print(result["reason"])

    if args.activate:
        update_preferences(
            pid,
            cv_version=args.version,
            reason=f"Activated CV {args.version}",
        )
        print(f"{args.version} is now the active CV.")


def cmd_upload_cv(args):
    from hiretrail.tools.cv_parser import parse_and_register_cv
    from hiretrail.memory.agent_memory import update_preferences

    pid, _ = _setup()
    result = parse_and_register_cv(pid, args.file)
    if not result["saved"]:
        print(result["reason"])
        return 1
    update_preferences(
        pid,
        cv_version=result["cv_version"],
        reason=f"Activated uploaded CV {result['cv_version']}",
    )
    print(
        f"Registered and activated {result['cv_version']} "
        f"({len(result['skills'])} skills, "
        f"{len(result['projects'])} projects)."
    )
    return 0


def cmd_approve(args):
    pid, _ = _setup()
    ok = resolve_pending_action(
        args.action_id, True, args.note, profile_id=pid
    )
    print("Approved." if ok else "Could not approve (not pending / not yours).")


def cmd_reject(args):
    pid, _ = _setup()
    ok = resolve_pending_action(
        args.action_id, False, args.note, profile_id=pid
    )
    print("Rejected." if ok else "Could not reject (not pending / not yours).")


def cmd_execute(args):
    pid, _ = _setup()
    results = execute_approved_actions(pid)
    print(f"Executed {sum(r['success'] for r in results)} action(s).")

    for r in results:
        print(" ", r["action_id"], r["status"], r["message"])


def cmd_logs(args):
    pid, _ = _setup()

    for row in get_execution_logs(pid, limit=args.limit):
        print(
            f"{row[8]} | {row[2]:<22} | {row[3]:<28} | {row[4]:<17} | "
            f"{row[6] or row[7] or ''}"
        )


def cmd_kits(args):
    pid, _ = _setup()
    kits = get_application_kits(pid, job_id=args.job_id)
    if not kits:
        print("No application kits found.")
        return 0
    for kit in kits:
        print(
            f"#{kit['id']} {kit['job_id']} | "
            f"critic={kit['critic_score']:.1f}/10 "
            f"({kit['critic_verdict']}) | revisions={kit['revision_count']} | "
            f"export={kit['exported_path'] or 'not exported'}"
        )
    return 0


def cmd_traces(args):
    pid, _ = _setup()
    traces = get_agent_traces(
        pid,
        run_id=args.run_id,
        job_id=args.job_id,
    )
    if not traces:
        print("No agent traces found.")
        return 0
    for trace in traces:
        print(
            f"{trace['created_at']} | {trace['run_id']} | "
            f"{trace['job_id']} | {trace['agent_name']} "
            f"(iteration {trace['iteration']})"
            + (
                f" | score={trace['score']:.1f}"
                if trace["score"] is not None else ""
            )
        )
        print("  Input :", trace["input_summary"])
        print("  Output:", trace["output_summary"])
    return 0


def cmd_recall(args):
    from hiretrail.memory.semantic_memory import recall_similar_episodes

    pid, _ = _setup()
    episodes = recall_similar_episodes(
        pid,
        args.query,
        top_k=args.top_k,
    )
    if not episodes:
        print("No similar episodes found.")
        return 0
    for episode in episodes:
        print(
            f"{episode['similarity_score']:.3f} | "
            f"{episode['source_type']} | job={episode['job_id'] or '-'} | "
            f"{episode['memory_text']}"
        )
    return 0


def cmd_eval(args):
    from hiretrail.eval.judge import generate_eval_summary

    pid, _ = _setup()
    report = generate_eval_summary(pid)
    print(f"=== Evaluation & telemetry for {pid} ===")
    for key, value in report["totals"].items():
        print(f"{key.replace('_', ' ').title():<30} {value}")
    faithfulness = report["faithfulness"]
    print("\n--- Application kit faithfulness ---")
    print(f"Kits evaluated                 {faithfulness['kits_evaluated']}")
    print(
        "Average faithfulness score    "
        f"{faithfulness['avg_faithfulness_score']:.3f}"
    )
    print(
        "Average grounded claim ratio  "
        f"{faithfulness['avg_grounded_claim_ratio']:.3f}"
    )
    safety = faithfulness["safety_passed"]
    print(f"Safety passed                  {safety if safety is not None else 'n/a'}")
    for kit in faithfulness["kits"]:
        print(
            f"  Kit #{kit['kit_id']} {kit['job_id']}: "
            f"faithfulness={kit['faithfulness_score']:.3f}, "
            f"grounded={kit['grounded_claim_ratio']:.3f}, "
            f"safety={kit['safety_passed']}"
        )
    return 0


def cmd_mcp_serve(args):
    from hiretrail.mcp_server import serve_stdio

    pid, _ = _setup()
    serve_stdio(profile_id=pid)
    return 0


def cmd_serve(args):
    import uvicorn

    _setup()
    uvicorn.run(
        "hiretrail.web.app:app",
        host=args.host,
        port=args.port,
        reload=False,
    )
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init").set_defaults(func=cmd_init)

    p = sub.add_parser("run-cycle")
    p.add_argument("--model", choices=["offline", "gemini"], default="gemini")
    p.add_argument("--external", action="store_true")
    p.add_argument("--no-memory", action="store_true")
    p.add_argument("--max-jobs", type=int, default=5)
    p.set_defaults(func=cmd_run_cycle)

    sub.add_parser("state").set_defaults(func=cmd_state)

    p = sub.add_parser("feedback")
    p.add_argument("job_id")
    p.add_argument("type")
    p.add_argument("text")
    p.set_defaults(func=cmd_feedback)

    p = sub.add_parser("set-roles")
    p.add_argument("roles", nargs="+")
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_set_roles)

    p = sub.add_parser("add-cv")
    p.add_argument("version")
    p.add_argument("--skills", nargs="+", required=True)
    p.add_argument("--summary", default="")
    p.add_argument("--activate", action="store_true")
    p.set_defaults(func=cmd_add_cv)

    p = sub.add_parser("upload-cv")
    p.add_argument("--file", required=True)
    p.set_defaults(func=cmd_upload_cv)

    for name, fn in (("approve", cmd_approve), ("reject", cmd_reject)):
        p = sub.add_parser(name)
        p.add_argument("action_id", type=int)
        p.add_argument("--note", required=True)
        p.set_defaults(func=fn)

    sub.add_parser("execute").set_defaults(func=cmd_execute)

    p = sub.add_parser("logs")
    p.add_argument("--limit", type=int, default=20)
    p.set_defaults(func=cmd_logs)

    p = sub.add_parser("kits")
    p.add_argument("--job-id")
    p.set_defaults(func=cmd_kits)

    p = sub.add_parser("traces")
    p.add_argument("--run-id")
    p.add_argument("--job-id")
    p.set_defaults(func=cmd_traces)

    p = sub.add_parser("recall")
    p.add_argument("--query", required=True)
    p.add_argument("--top-k", type=int, default=3)
    p.set_defaults(func=cmd_recall)

    sub.add_parser("eval").set_defaults(func=cmd_eval)
    sub.add_parser("mcp-serve").set_defaults(func=cmd_mcp_serve)

    p = sub.add_parser("serve")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
