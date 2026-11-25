"""Command-line interface for verifying, compiling, and playing Story cases."""

import argparse
import json
import sys
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .compiler import check_c2, generate_case, write_scenes, write_trial
from .llm import DEFAULT_EFFORT, DEFAULT_MODELS, ModelSettings, _home, _parse_json_object, _with_siwc_token, model_settings
from .pack import load_pack
from .story import Game, load_story
from .story.app import StoryApp
from .story.library import StoryLibrary


def _dump(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_serve(args) -> int:
    from .server import serve

    try:
        pack = load_pack(args.pack)
        library = StoryLibrary.load(pack, args.state_dir)
        source = args.case.resolve() if args.case is not None else None
        chapter = None
        if library is not None:
            chapters = library.catalog.chapters
            chapter = chapters[0] if source is None else next(
                (entry for entry in chapters if library.catalog.path_for(entry) == source), None
            )
        if chapter is not None:
            case, active = library.select("chapter", chapter.id)
        else:
            source = source or pack.directory / "story.json"
            case, active = load_story(source), None
        app = StoryApp(Game(case, pack), pack, library, active_entry=active)
        serve(app, args.host, args.port)
    except (OSError, ValueError) as error:
        print(f"Could not serve Story case: {error}", file=sys.stderr)
        return 1
    return 0


class _SmokeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    ok: bool
    echo: str
    items: list[str]


def _smoke_failure(code: str | None, message: str, status: int | None = None) -> dict:
    failure = {"ok": False, "code": code, "message": message}
    if status is not None:
        failure["status"] = status
    return failure


def _siwc_smoke_models(settings: ModelSettings) -> dict:
    from . import siwc

    try:
        catalog = _with_siwc_token(settings.home, siwc.list_models).get("models")
    except siwc.SIWCError as error:
        return _smoke_failure(error.code, str(error), error.status)
    if not isinstance(catalog, list):
        return _smoke_failure("invalid_model_catalog", "The account catalog did not contain a models array.")
    models = [model for model in catalog if isinstance(model, dict) and isinstance(model.get("slug"), str)]
    visible = [{"slug": model["slug"], "display_name": model.get("display_name")} for model in models
               if model.get("visibility") == "list"]
    available = any(model["slug"] == settings.model for model in models)
    report = {"ok": available, "available": available, "visible": visible}
    if not available:
        report.update(code="model_unavailable", message="The requested model is absent from the account catalog.")
    return report


def _siwc_smoke_inference(settings: ModelSettings, check: str) -> dict:
    from . import siwc

    structured = check == "structured"
    prompt = ('Return an object with ok set to true, echo set to "Hello, world!", and items set to ["smoke"].'
              if structured else "Say exactly: Hello, world!")
    instructions = ("Return JSON that matches the supplied schema." if structured
                    else "Follow the user's instructions exactly.")
    started = time.monotonic()
    try:
        payload = siwc.responses_payload(model=settings.model, instructions=instructions, prompt=prompt,
                                         schema=_SmokeOutput.model_json_schema() if structured else None,
                                         effort=settings.effort if check == "effort" else None)
        if structured:
            payload["text"]["format"]["name"] = "smoke_schema"
        result = _with_siwc_token(settings.home, lambda token: siwc.stream_response(
            token, payload, timeout_s=settings.timeout_s,
        ))
    except siwc.SIWCError as error:
        return {**_smoke_failure(error.code, str(error), error.status), "elapsed_s": round(time.monotonic() - started, 3)}

    report = {"ok": True, "tools_count": 0, "elapsed_s": round(time.monotonic() - started, 3),
              "usage": result.usage}
    if check == "plain":
        if result.text == "Hello, world!":
            report["output"] = result.text
            counts = [result.usage.get(name) for name in ("input_tokens", "output_tokens")]
            if not all(type(count) is int and count >= 0 for count in counts):
                report.update(_smoke_failure("missing_usage", "The response must report input and output tokens."))
        else:
            report.update(_smoke_failure("unexpected_output", 'The plain response must be exactly "Hello, world!".'))
    if structured:
        try:
            report["output"] = _SmokeOutput.model_validate(_parse_json_object(result.text)).model_dump(mode="json")
        except (ValueError, RecursionError):
            report.update(_smoke_failure("invalid_structured_output", "The response did not match smoke_schema."))
    return report


def _siwc_smoke(args) -> int:
    settings = model_settings("siwc", args.model, args.effort, timeout_s=120)
    checks = {"models_check": _siwc_smoke_models(settings),
              "plain_check": _siwc_smoke_inference(settings, "plain"),
              "effort_check": _siwc_smoke_inference(settings, "effort"),
              "structured_output_check": _siwc_smoke_inference(settings, "structured")}
    ok = all(check["ok"] for check in checks.values())
    _dump({"ok": ok, "model": settings.model, "effort": settings.effort, **checks})
    return 0 if ok else 1


def cmd_siwc(args) -> int:
    from . import siwc

    if args.siwc_op == "smoke":
        return _siwc_smoke(args)
    home = _home()
    try:
        if args.siwc_op == "login":
            credentials = siwc.login(home, no_browser=args.no_browser, manual_callback=args.manual,
                                     port=args.port, agent_name=args.agent_name, new_registration=args.new_registration)
        else:
            credentials = siwc.load_credentials(home)
        if credentials is None:
            _dump({"registered": False, "email": None, "subject": None, "client_id": None,
                   "ext_agent_host_id": siwc.load_host_id(home), "scopes": [], "expires_at": None})
        else:
            _dump({"registered": True, "email": credentials.email, "subject": credentials.subject,
                   "client_id": credentials.client_id, "ext_agent_host_id": credentials.ext_agent_host_id,
                   "scopes": credentials.scopes, "expires_at": credentials.expires_at})
    except siwc.SIWCError as error:
        print(f"siwc {args.siwc_op}: {error}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="culprit", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, module, help_text in (
        ("verify", check_c2, "Verify a Story case or logic export"),
        ("generate", generate_case, "Generate a verified Story case"),
        ("rewrite-trial", write_trial, "Rewrite trial dialogue"),
        ("rewrite-scenes", write_scenes, "Rewrite investigation scenes"),
    ):
        command = commands.add_parser(name, help=help_text, description=help_text)
        if name in {"verify", "rewrite-scenes"}:
            module.add_arguments(command, require_pack=True)
        else:
            module.add_arguments(command)
        command.set_defaults(run=module.run, command_parser=command)
        if name == "verify":
            command.set_defaults(validate_story=True)
        if name == "rewrite-scenes":
            command.set_defaults(v2=True, rewrite=True)

    serve = commands.add_parser("serve", help="Play a Story case in the web viewer")
    serve.add_argument("case", type=Path, nargs="?", help="Case file, or the pack's opening chapter or story.json")
    serve.add_argument("--pack", type=Path, required=True)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--state-dir", type=Path, help="Directory for chapter progress and custom cases")
    serve.set_defaults(run=cmd_serve)

    signin = commands.add_parser("siwc", help="Manage Sign in with ChatGPT")
    signin.set_defaults(run=cmd_siwc)
    operations = signin.add_subparsers(dest="siwc_op", required=True)
    login = operations.add_parser("login", help="Authorize ChatGPT plan usage")
    login.add_argument("--no-browser", action="store_true", help="Print the authorization URL")
    login.add_argument("--manual", action="store_true", help="Paste the complete callback URL")
    login.add_argument("--port", type=int, default=1455, help="Preferred loopback callback port")
    login.add_argument("--agent-name", default="culprit", help="App name shown during registration")
    login.add_argument("--new-registration", action="store_true", help="Register a new OAuth client")
    operations.add_parser("status", help="Show registration status")
    smoke = operations.add_parser("smoke", help="Check models and tool-free inference")
    smoke.add_argument("--model", default=DEFAULT_MODELS["siwc"])
    smoke.add_argument("--effort", default=DEFAULT_EFFORT)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
