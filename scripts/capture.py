"""Capture evidence screenshots and a short recording with Playwright.

Run only while holding the `capture` lock, against the one dev server (docs/workflow.md).

    .venv/bin/python scripts/capture.py --base-url http://localhost:8000 / /about/
    .venv/bin/python scripts/capture.py --base-url http://localhost:8000 --login / --publish 42

Login: `--login` signs in through the login form with CAPTURE_EMAIL and CAPTURE_PASSWORD
from the environment (a local test user only). `--session` reuses the Django session id in
CAPTURE_SESSION.

Flow file (JSON list) for `--flow`, recorded as one video:

    [{"goto": "/"}, {"click": "text=Sign in"}, {"fill": ["#id_login", "test@example.com"]},
     {"press": ["#id_password", "Enter"]}, {"wait": 500}]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin

WIDTHS = (390, 1440)
THEMES = ("light", "dark")
HEIGHT = 900
STEP_KINDS = ("goto", "click", "fill", "press", "wait")

# The base layout reads `data-bs-theme` on <html>. Set it once the parser has built the page,
# and again after load (see apply_theme). Also hide the debug toolbar so it never covers a shot.
THEME_SCRIPT = """
document.addEventListener("DOMContentLoaded", () => {
  document.documentElement.setAttribute("data-bs-theme", %s);
  const style = document.createElement("style");
  style.textContent = "#djDebug, #djDebugRoot { display: none !important; }";
  document.head.append(style);
});
"""


def slugify(path: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")
    return slug or "home"


def load_flow(path: Path) -> list[dict]:
    steps = json.loads(path.read_text())
    if not isinstance(steps, list):
        raise ValueError("flow must be a JSON list of steps")
    for step in steps:
        if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in STEP_KINDS:
            raise ValueError(f"bad step {step!r}; use one of {', '.join(STEP_KINDS)}")
    return steps


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Screenshot pages at 390/1440 in light and dark.")
    p.add_argument("paths", nargs="*", help="paths to capture, like / or /plan/")
    p.add_argument("--base-url", default=f"http://localhost:{os.environ.get('PORT', '8000')}")
    p.add_argument("--out", type=Path, default=Path.home() / ".cache/callie/captures")
    p.add_argument("--widths", type=int, nargs="+", default=list(WIDTHS))
    p.add_argument("--themes", nargs="+", choices=THEMES, default=list(THEMES))
    auth = p.add_mutually_exclusive_group()
    auth.add_argument(
        "--login", action="store_true", help="sign in with CAPTURE_EMAIL and CAPTURE_PASSWORD"
    )
    auth.add_argument(
        "--session", action="store_true", help="reuse the Django session id in CAPTURE_SESSION"
    )
    p.add_argument("--login-path", default=os.environ.get("CAPTURE_LOGIN_PATH", "/login/"))
    p.add_argument("--flow", type=Path, help="JSON list of goto/click/fill/press/wait steps")
    p.add_argument("--flow-name", default="flow", help="video file name, without extension")
    p.add_argument("--flow-width", type=int, default=390)
    p.add_argument("--flow-theme", choices=THEMES, default="light")
    p.add_argument("--publish", type=int, metavar="PR_NUMBER", help="push to the evidence branch")
    args = p.parse_args(argv)
    if not args.paths and not args.flow:
        p.error("give at least one path or --flow")
    if args.flow:
        try:
            args.steps = load_flow(args.flow)
        except (OSError, ValueError) as e:
            p.error(f"--flow: {e}")
    else:
        args.steps = []
    if args.login and not (os.environ.get("CAPTURE_EMAIL") and os.environ.get("CAPTURE_PASSWORD")):
        p.error("--login needs CAPTURE_EMAIL and CAPTURE_PASSWORD in the environment")
    if args.session:
        args.session = os.environ.get("CAPTURE_SESSION") or p.error(
            "--session needs CAPTURE_SESSION in the environment"
        )
    else:
        args.session = None
    return args


def shot_name(path: str, width: int, theme: str) -> str:
    return f"{slugify(path)}-{width}-{theme}.png"


def new_context(browser, args, width: int, theme: str, video_dir: Path | None = None):
    opts = {"viewport": {"width": width, "height": HEIGHT}, "color_scheme": theme}
    if video_dir:
        opts |= {"record_video_dir": str(video_dir), "record_video_size": opts["viewport"]}
    context = browser.new_context(**opts)
    context.add_init_script(THEME_SCRIPT % json.dumps(theme))
    if args.session:
        context.add_cookies([{"name": "sessionid", "value": args.session, "url": args.base_url}])
    if args.login:
        page = context.new_page()
        page.goto(urljoin(args.base_url, args.login_path))
        page.fill("input[name=login]", os.environ["CAPTURE_EMAIL"])
        page.fill("input[name=password]", os.environ["CAPTURE_PASSWORD"])
        with page.expect_navigation():
            page.press("input[name=password]", "Enter")
        page.close()
    return context


def apply_theme(page, theme: str) -> None:
    page.evaluate("t => document.documentElement.setAttribute('data-bs-theme', t)", theme)


def run_step(page, base_url: str, step: dict) -> None:
    kind, value = next(iter(step.items()))
    if kind == "goto":
        page.goto(urljoin(base_url, value))
    elif kind == "click":
        page.click(value)
    elif kind == "fill":
        page.fill(*value)
    elif kind == "press":
        page.press(*value)
    elif kind == "wait":
        page.wait_for_timeout(value)


def capture(args) -> list[Path]:
    from playwright.sync_api import sync_playwright

    args.out.mkdir(parents=True, exist_ok=True)
    files = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            for width in args.widths:
                for theme in args.themes:
                    context = new_context(browser, args, width, theme)
                    page = context.new_page()
                    for path in args.paths:
                        # Not "networkidle": django-browser-reload holds a stream open.
                        page.goto(urljoin(args.base_url, path), wait_until="load")
                        apply_theme(page, theme)
                        page.wait_for_timeout(300)
                        target = args.out / shot_name(path, width, theme)
                        page.screenshot(path=target, full_page=True)
                        files.append(target)
                        print(target)
                    context.close()
            if args.steps:
                files.append(record_flow(browser, args))
        finally:
            browser.close()
    return files


def record_flow(browser, args) -> Path:
    with tempfile.TemporaryDirectory() as tmp:
        context = new_context(browser, args, args.flow_width, args.flow_theme, Path(tmp))
        page = context.new_page()
        for step in args.steps:
            run_step(page, args.base_url, step)
        page.wait_for_timeout(500)
        target = args.out / f"{args.flow_name}.webm"
        context.close()
        page.video.save_as(target)
    print(target)
    return target


def git(*cmd: str, cwd: Path | str = ".") -> str:
    return subprocess.run(
        ["git", *cmd], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def repo_slug() -> str:
    url = git("remote", "get-url", "origin")
    match = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    if not match:
        raise SystemExit(f"origin is not a GitHub remote: {url}")
    return match.group(1)


def publish(files: list[Path], pr: int, branch: str = "evidence") -> list[str]:
    """Commit files to pr-<N>/ on the orphan evidence branch from a temporary worktree."""
    exists = bool(git("ls-remote", "--heads", "origin", branch))
    tmp = Path(tempfile.mkdtemp(prefix="callie-evidence-"))
    local = f"evidence-publish-{os.getpid()}"
    try:
        if exists:
            git("fetch", "-q", "origin", branch)
            git("worktree", "add", "-q", "--detach", str(tmp), "FETCH_HEAD")
        else:
            git("worktree", "add", "-q", "--detach", str(tmp), "HEAD")
            git("checkout", "-q", "--orphan", local, cwd=tmp)
            git("rm", "-rqf", "--ignore-unmatch", ".", cwd=tmp)
        # Hooks are shared across worktrees; an empty config lets them run on this branch.
        config = tmp / ".pre-commit-config.yaml"
        if not config.exists():
            config.write_text("repos: []\n")
        dest = tmp / f"pr-{pr}"
        dest.mkdir(exist_ok=True)
        for f in files:
            shutil.copy2(f, dest / f.name)
        git("add", "-A", cwd=tmp)
        if git("status", "--porcelain", cwd=tmp):
            git("commit", "-q", "-m", f"evidence for #{pr}", cwd=tmp)
            git("push", "-q", "origin", f"HEAD:refs/heads/{branch}", cwd=tmp)
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tmp)], capture_output=True)
        subprocess.run(["git", "branch", "-D", local], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)
    base = f"https://github.com/{repo_slug()}/blob/{branch}/pr-{pr}"
    return [
        f"![{f.stem}]({base}/{f.name}?raw=true)"
        if f.suffix == ".png"
        else f"[{f.name}]({base}/{f.name}?raw=true)"
        for f in files
    ]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    files = capture(args)
    if args.publish:
        print()
        print("\n".join(publish(files, args.publish)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
