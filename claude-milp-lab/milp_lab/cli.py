import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys


def doctor():
    from .agents import find_claude
    result = {"python": sys.version.split()[0], "python_executable": sys.executable,
              "claude": find_claude(),
              "gateway_url_configured": bool(os.environ.get("ANTHROPIC_BASE_URL")),
              "credential_configured": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")),
              "litellm_installed": importlib.util.find_spec("litellm") is not None}
    result["builtin_bridge_available"] = importlib.util.find_spec("milp_lab.bridge") is not None
    try:
        import pyscipopt
        from pyscipopt import Model
        model = Model()
        result["pyscipopt"] = pyscipopt.__version__
        result["scip"] = f"{model.getMajorVersion()}.{model.getMinorVersion()}.{model.getTechVersion()}"
        result["scip_ready"] = True
    except Exception as exc:
        result.update(scip_ready=False, scip_error=str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["scip_ready"] else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Claude Code multi-agent MILP specialization")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="Check local dependencies; never prints credentials")
    for name in ("demo", "optimize"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--project", default="examples/facility")
        cmd.add_argument("--config")
        cmd.add_argument("--output", default="runs")
        cmd.add_argument("--team", help="Editable Agent Team Studio design JSON")
        cmd.add_argument("--joint", action="store_true", help="Train and freeze the joint MILP / SCIP team")
        cmd.add_argument("--operator-design",action="store_true")
        cmd.add_argument("--evolve-step",choices=['seed','mutate','full'])
        cmd.add_argument("--hard-backend",choices=['design','full'])
        cmd.add_argument("--codesign",choices=['design','full'])
        cmd.add_argument("--adaptive-backend",choices=['design','full','repair'])
        cmd.add_argument("--hard-pool")
        cmd.add_argument("--parent-trial")
        cmd.add_argument("--generations",type=int,choices=range(2,7),default=2)
        cmd.add_argument("--extended", action="store_true", help="Expand the joint training and test plan")
        cmd.add_argument("--full-pipeline", action="store_true", help="Run fresh MILP team, search, selector, holdouts and release")
    studio = sub.add_parser("studio", help="Open the local visual team designer")
    studio.add_argument("--root", default=str(Path(__file__).resolve().parent.parent))
    studio.add_argument("--port", type=int, default=8765)
    gw = sub.add_parser("gateway-config", help="Generate LiteLLM bridge configuration using environment references")
    gw.add_argument("--output", default="gateway.local.yaml")
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor()
        if args.command == "studio":
            from .studio import make_server
            server = make_server(Path(args.root), args.port)
            print(f"Agent Team Studio: http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
            return 0
        if args.command == "gateway-config":
            from .gateway import prepare_gateway
            print(prepare_gateway(Path(args.output)))
            return 0
        if args.codesign:
            if args.command!='optimize':raise ValueError('Claude Code required')
            from .codesign_team import launch
            print(launch(args))
            return 0
        if args.adaptive_backend:
            if args.command!='optimize':raise ValueError('Claude Code required')
            from .adaptive_team import launch
            print(launch(args))
            return 0
        if args.hard_backend:
            if args.command!='optimize':raise ValueError('Claude Code required')
            from .backend_team import launch
            print(launch(args))
            return 0
        if args.evolve_step:
            if args.command!='optimize':raise ValueError('Claude Code required')
            import re
            if args.parent_trial and not re.fullmatch('[0-9]{8}-[0-9]{6}-[a-f0-9]{6}',args.parent_trial):
                raise ValueError('Invalid parent trial')
            from .evolution_team import launch
            print(launch(Path(args.team),Path(args.output),args.evolve_step,args.parent_trial,args.generations))
            return 0
        if args.operator_design:
            if args.command!='optimize':raise ValueError('Claude Code required')
            from .operator_team import design
            print(design(Path(args.team),Path(args.output)))
            return 0
        if args.joint:
            if args.command != "optimize" or args.full_pipeline:
                raise ValueError("Select joint optimize only")
            from .joint_pipeline import run_joint
            run_joint(Path(args.team), Path(args.output), args.extended)
            return 0
        from .orchestrator import load_config, optimize
        config = load_config(args.config)
        if args.command == "demo":
            config["rounds"] = 1
        from .storage import read_json
        team = read_json(args.team) if args.team else None
        if args.full_pipeline:
            if args.command!='optimize':raise ValueError('The full pipeline requires real optimize mode')
            from .full_pipeline import run_pipeline
            run=run_pipeline(Path(args.project),config,Path(args.output),team)
        else:
            run = optimize(Path(args.project), config, Path(args.output), demo=args.command == "demo", team=team)
        print(f"Run: {run}\nProduction bundle: {run / 'bundle'}")
        return 0
    except Exception as exc:
        # Agents/runner sanitize provider errors; never print environment or credential values here.
        from .agents import redact
        print(f"Error: {redact(str(exc))}", file=sys.stderr)
        return 1
