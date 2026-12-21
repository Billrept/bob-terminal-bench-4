"""Harbor custom agent wrapper for IBM BOB (Bob Shell) — Terminal-Bench 4.0 edition.

Runs ``bob run`` non-interactively inside each Terminal-Bench task container.

Requires harbor==0.22.0. See the README for the sample launcher.

Agent configuration:
* Bob Shell is installed from the public npm registry (``@ibm/bob@$BOB_VERSION``)
  because the IBM S3 tarball stops at 2.0.2. Default version: 2.1.0.
* Premium extensions: VSIX files from ``BOB_EXTENSIONS_DIR`` (host) are seeded
  into the container's ``~/.bob/extensions/`` so ``bob run`` loads them via its
  entitlement check. Verified installable headlessly: IBM.bob-java@1.0.4,
  IBM.bob-z-extension@3.1.11. (DevSecOps and IBM i are IDE-only VSIX with no
  ``bob.main`` entry point and cannot run in Bob Shell.)
* Skills: skill folders from ``BOB_SKILLS_DIR`` (host) are seeded into
  ``~/.bob/skills/`` and auto-activation is allowed headlessly via
  ``approval.allowed_permissions=["skill"]`` in ``~/.bob/settings/settings.json``.
* Search: ``enable_search=true`` enables Bob Shell's NATIVE experimental web
  tools (``web_search`` + ``web_fetch``) via ``experiments.webSearch`` /
  ``experiments.webFetch`` in the container's ``~/.bob/settings/settings.json``.
  Search runs server-side through Bob's own API (entitled by ``BOB_API_KEY``,
  spend included in ``session_costs``). No MCP server, no external search key.

Design notes
------------
* ``BaseInstalledAgent`` so BOB is installed *inside* the task container,
  matching how Harbor integrates Claude Code / Codex CLI.
* ``run()`` writes the Harbor instruction to a file and pipes it to
  ``bob run --format json`` to avoid shell-quoting blowups, then persists the
  raw JSON to the trial logs and populates ``AgentContext``.
* Auth is via ``BOB_API_KEY`` (Inference scope). If your key is type
  ``general``, also pass ``BOB_TEAM_ID`` / ``--team-id``.
"""

from __future__ import annotations

import json
import os
import shlex
import tempfile
from pathlib import Path
from typing import Any, override

from harbor.agents.installed.base import (
    BaseInstalledAgent,
    CliFlag,
    EnvVar,
    with_prompt_template,
)
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext


class BobAgent(BaseInstalledAgent):
    SUPPORTS_ATIF = False

    CLI_FLAGS: Any = [
        CliFlag("max_turns", cli="--max-turns", type="int",
                default=80, env_fallback="BOB_MAX_TURNS"),
        CliFlag("max_cost", cli="--max-cost", type="str",
                default=None, env_fallback="BOB_MAX_COST"),
        CliFlag("mode", cli="--mode", type="enum",
                choices=["agent", "plan", "ask", "auto"],
                default="agent", env_fallback="BOB_MODE"),
        CliFlag("disable_mcp", cli="--disable-mcp", type="bool",
                default=False, env_fallback="BOB_DISABLE_MCP"),
        CliFlag("disable_subagents", cli="--disable-subagents", type="bool",
                default=False, env_fallback="BOB_DISABLE_SUBAGENTS"),
        CliFlag("disable_tool_groups", cli="--disable-tool-groups", type="str",
                default=None, env_fallback="BOB_DISABLE_TOOL_GROUPS"),
        CliFlag("team_id", cli="--team-id", type="str",
                default=None, env_fallback="BOB_TEAM_ID"),
        CliFlag("enable_search", cli="--enable-search", type="bool",
                default=False, env_fallback="BOB_ENABLE_SEARCH"),
        CliFlag("install_extensions", cli="--install-extensions", type="bool",
                default=True, env_fallback="BOB_INSTALL_EXTENSIONS"),
        CliFlag("node_heap_mb", cli="--node-heap-mb", type="int",
                default=None, env_fallback="BOB_NODE_HEAP_MB"),
    ]
    ENV_VARS: Any = [
        EnvVar("bob_version", env="BOB_VERSION", type="str",
               default="2.1.0", env_fallback="BOB_VERSION"),
        EnvVar("node_version", env="BOB_NODE_VERSION", type="str",
               default="24.19.0", env_fallback="BOB_NODE_VERSION"),
        EnvVar("extensions_dir", env="BOB_EXTENSIONS_DIR", type="str",
               default=None, env_fallback="BOB_EXTENSIONS_DIR"),
        EnvVar("skills_dir", env="BOB_SKILLS_DIR", type="str",
               default=None, env_fallback="BOB_SKILLS_DIR"),
    ]

    AUTH_ENV_KEYS = ("BOB_API_KEY", "BOB_TEAM_ID")

    # Web search: Bob Shell 2.1.0 ships NATIVE experimental web tools behind
    # settings flags — `experiments.webSearch` (web_search: "Search the public
    # web for current information. Returns result titles, URLs, and snippets.")
    # and `experiments.webFetch` (web_fetch). They run server-side through
    # Bob's own API client, entitled by BOB_API_KEY, with spend tracked in
    # session_costs. Verified live 2026-11-12 (web_search answered a
    # current-events query). enabled via the enable_search agent flag.

    # Premium-package mode selection. mode="auto" applies these conservative
    # rules to each task instruction and records the decision in the trial
    # logs (mode-decision.txt). Analysis of all 63 subset tasks on
    # 2026-11-12 found ZERO matching tasks (freecad-spring-clip's "spring" is
    # a mechanical coil spring, not Spring Framework), so `auto` is expected
    # to select `agent` for every task; the mechanism exists so the plan is
    # operational and auditable rather than implicit. Premium-package SKILLS
    # (java-upgrade, java-unit-testing, vulnerabilities-remediation, ...) are
    # loaded in every container via the seeded extensions and auto-activate by
    # description matching without any mode switch.
    MODE_AUTO_RULES: Any = [
        (
            "java-modernization",
            "Java upgrade / JUnit generation / Spring-Jakarta-Liberty-Quarkus "
            "modernization (IBM.bob-java mode)",
            r"\b(java\s*\d{1,2}\b|junit|spring\s+(boot|framework)|jakarta\s+ee|"
            r"\bjsf\b|maven|gradle\b|tomcat|weblogic|websphere|liberty|quarkus)\b",
        ),
        (
            "z-code",
            "COBOL / PL-I / JCL / CICS / IMS / z-OS mainframe work "
            "(IBM.bob-z-extension mode)",
            r"\b(cobol|pl/\s*i|pl1\b|jcl\b|cics\b|z/?os\b|hlasm|ims\s+db|"
            r"vsam|mainframe)\b",
        ),
    ]

    @staticmethod
    @override
    def name() -> str:
        return "bob"

    @override
    def version(self) -> str | None:
        return self._resolved_env_vars.get("BOB_VERSION")

    @override
    def get_version_command(self) -> str | None:
        return 'export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; bob -v 2>/dev/null'

    # ------------------------------------------------------------------ #
    # install                                                              #
    # ------------------------------------------------------------------ #

    @override
    async def install(self, environment: BaseEnvironment) -> None:
        bob_version = self._resolved_env_vars.get("BOB_VERSION") or "2.1.0"
        node_version = self._resolved_env_vars.get("BOB_NODE_VERSION") or "24.19.0"

        # Fast path: requested version already present.
        check = await environment.exec(
            command='export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; '
            "command -v node >/dev/null 2>&1 && command -v bob >/dev/null 2>&1",
        )
        if check.return_code == 0:
            ver = await environment.exec(
                command='export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; '
                "bob -v 2>/dev/null",
            )
            first_line = (ver.stdout or "").strip().splitlines()
            if first_line and first_line[0].strip() == bob_version:
                self.logger.debug("Bob Shell %s already installed", first_line[0].strip())
                await self._install_extras(environment)
                return

        await self.ensure_system_dependencies(
            environment,
            ("curl", "bash", "git", "ca_certificates", "xz", "tar", "procps"),
        )

        # Node from nodejs.org dist (apt's nodejs is too old for Bob >=22.15).
        # One retry with backoff: a transient network blip on 2026-11-11
        # 19:42-19:46Z killed 8/8 trials (npm fetch + API calls); retries
        # make the install resilient to such windows.
        await self.exec_as_root(
            environment,
            command=(
                "set -euo pipefail; "
                f"NODE_VER={shlex.quote(node_version)}; "
                'ARCH="$(uname -m)"; '
                'case "$ARCH" in x86_64) NODE_ARCH=x64;; aarch64|arm64) NODE_ARCH=arm64;; '
                '*) echo "unsupported arch: $ARCH" >&2; exit 1;; esac; '
                "NEED_NODE=1; "
                'if command -v node >/dev/null 2>&1; then '
                'CUR="$(node -p \'process.versions.node\' 2>/dev/null || echo 0)"; '
                'if [ "$CUR" = "$NODE_VER" ]; then NEED_NODE=0; fi; fi; '
                'if [ "$NEED_NODE" = "1" ]; then '
                'echo "[bob-agent] installing node $NODE_VER ($NODE_ARCH)"; '
                'curl -fsSL --retry 3 --retry-delay 5 '
                '"https://nodejs.org/dist/v$NODE_VER/node-v$NODE_VER-linux-$NODE_ARCH.tar.xz" '
                "-o /tmp/node.tar.xz "
                "|| { sleep 10; curl -fsSL --retry 3 --retry-delay 5 "
                '"https://nodejs.org/dist/v$NODE_VER/node-v$NODE_VER-linux-$NODE_ARCH.tar.xz" '
                "-o /tmp/node.tar.xz; }; "
                "tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1; "
                "rm -f /tmp/node.tar.xz; "
                "fi; "
                "node --version; npm --version"
            ),
        )

        # Bob Shell from the public npm registry. The IBM S3 tarball
        # (bobshell-<ver>.tgz) stops at 2.0.2; 2.1.0 is published as @ibm/bob.
        # Retry ladder: npm -> npm (10s backoff) -> manual tarball extract
        # (for images whose own node/npm pair is broken, e.g. react-lead-form
        # fails npm with "Class extends value undefined"). The package has no
        # hard dependencies, so direct extraction + a wrapper script works.
        await self.exec_as_root(
            environment,
            command=(
                "set -euo pipefail; "
                f"BOB_VER={shlex.quote(bob_version)}; "
                'export PATH="/usr/local/bin:$PATH"; '
                'echo "[bob-agent] installing @ibm/bob@$BOB_VER from npm"; '
                "npm install --registry=https://registry.npmjs.org/ "
                "--progress=false --loglevel=error -g @ibm/bob@$BOB_VER "
                "|| { echo '[bob-agent] npm install failed; retrying in 10s'; sleep 10; "
                "npm install --registry=https://registry.npmjs.org/ "
                "--progress=false --loglevel=error -g @ibm/bob@$BOB_VER; } "
                "|| { echo '[bob-agent] npm failed twice; manual tarball install'; "
                "curl -fsSL --retry 3 "
                "\"https://registry.npmjs.org/@ibm/bob/-/bob-$BOB_VER.tgz\" "
                "-o /tmp/bobpkg.tgz; "
                "mkdir -p /usr/local/lib/node_modules/@ibm; "
                "tar -xzf /tmp/bobpkg.tgz -C /usr/local/lib/node_modules/@ibm; "
                "rm -rf /usr/local/lib/node_modules/@ibm/bob; "
                "mv /usr/local/lib/node_modules/@ibm/package "
                "/usr/local/lib/node_modules/@ibm/bob; "
                "rm -f /tmp/bobpkg.tgz; "
                "printf '#!/bin/sh\\nexec /usr/local/bin/node "
                "/usr/local/lib/node_modules/@ibm/bob/dist/bob.js "
                "'\"'\"'\\$@'\"'\"'\\n' > /usr/local/bin/bob; "
                "chmod +x /usr/local/bin/bob; }; "
                'NPM_BIN="$(npm prefix -g)/bin"; '
                'if command -v bob >/dev/null 2>&1; then echo "[bob-agent] bob on PATH"; '
                'elif test -x "$NPM_BIN/bob" && test "$NPM_BIN" != /usr/local/bin; then '
                'ln -s "$NPM_BIN/bob" /usr/local/bin/bob; '
                'else echo "[bob-agent] bob not linked, searching..."; '
                'CAND="$(find "$(npm root -g)" -maxdepth 3 -name bob -type f -print -quit 2>/dev/null || true)"; '
                'if test -n "$CAND" && test "$CAND" != /usr/local/bin/bob; then '
                'chmod +x "$CAND"; ln -s "$CAND" /usr/local/bin/bob; '
                'echo "[bob-agent] linked $CAND"; fi; fi; '
                'export PATH="$NPM_BIN:/usr/local/bin:$PATH"; '
                "command -v bob; bob -v"
            ),
        )

        await self.exec_as_agent(
            environment,
            command=(
                "set -euo pipefail; "
                'export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; '
                "command -v bob && bob -v"
            ),
        )

        await self._install_extras(environment)

    async def _install_extras(self, environment: BaseEnvironment) -> None:
        """Seed premium extensions, skills, and bob settings (approval + web tools)."""
        await self._resolve_bob_config_base(environment)
        if self._flag("install_extensions"):
            await self._install_extensions(environment)
        await self._install_skills(environment)
        await self._install_bob_settings(environment)

    async def _resolve_bob_config_base(self, environment: BaseEnvironment) -> None:
        """Resolve a writable .bob config dir (absolute path).

        Default: ``$HOME/.bob``. Fallback for hostile images (e.g.
        risk-scorer-replay has an unwritable HOME=/tmp; rs-archive-clone has
        a read-only /home/agent): the task workspace's ``.bob``, which bob
        also natively watches for project-level assets — and we pass
        ``--config-dir`` at run time so extension/skill loading follows.
        """
        if getattr(self, "_bob_config_base", None):
            return
        check = await self.exec_as_agent(
            environment,
            command=(
                # NOTE: test with touch, not mkdir -p — mkdir -p succeeds on
                # pre-existing (root-owned) dirs and is not a writability
                # test (rs-archive-clone bug: /home/agent/.bob exists but
                # is unwritable; mkdir passed, mv failed with EPERM).
                'if mkdir -p "$HOME/.bob/extensions" 2>/dev/null '
                '&& touch "$HOME/.bob/extensions/.wtest" 2>/dev/null; then '
                'rm -f "$HOME/.bob/extensions/.wtest"; '
                'echo "DEFAULT $HOME/.bob"; '
                'elif mkdir -p "$PWD/.bob/extensions" 2>/dev/null '
                '&& touch "$PWD/.bob/extensions/.wtest" 2>/dev/null; then '
                'rm -f "$PWD/.bob/extensions/.wtest"; '
                'echo "FALLBACK $PWD/.bob"; '
                'elif mkdir -p /var/tmp/bob-config/extensions 2>/dev/null '
                '&& touch /var/tmp/bob-config/extensions/.wtest 2>/dev/null; then '
                'rm -f /var/tmp/bob-config/extensions/.wtest; '
                'echo "FALLBACK /var/tmp/bob-config"; '
                'else echo "DEFAULT $HOME/.bob"; fi'
            ),
        )
        out = (check.stdout or "").strip().splitlines()
        line = out[-1].split() if out else []
        if len(line) >= 2:
            self._bob_config_default = line[0] == "DEFAULT"
            self._bob_config_base = line[1]
        else:
            self._bob_config_default = True
            self._bob_config_base = "$HOME/.bob"
        self.logger.info(
            "[bob-agent] bob config dir: %s (default=%s)",
            self._bob_config_base,
            self._bob_config_default,
        )

    async def _chmod_readable(self, environment: BaseEnvironment, path: str) -> None:
        """Make an uploaded file readable by the agent user.

        Uploads land root-owned with restrictive modes; in hostile images
        the non-root agent user cannot even READ them (Permission denied on
        cp/cat — caught on the settings upload after extensions/skills
        passed their list-only checks). Root chmod is unconditional.
        """
        await self.exec_as_root(
            environment, command=f"chmod 644 {shlex.quote(path)}"
        )

    # -- premium extensions ------------------------------------------------

    async def _install_extensions(self, environment: BaseEnvironment) -> None:
        """Copy entitled premium-extension VSIX files into the container.

        Bob Shell loads VSIX packages found in ``~/.bob/extensions/`` at run
        time (extracting to ``~/.bob/extensions/.cache/``); activation is
        gated by the API key's entitlement. We upload from the host so every
        trial gets the same extension versions without hitting Open VSX.
        """
        ext_dir = self._resolved_env_vars.get("BOB_EXTENSIONS_DIR")
        if not ext_dir:
            self.logger.info("BOB_EXTENSIONS_DIR unset; skipping premium extensions")
            return
        vsix_files = sorted(Path(ext_dir).glob("*.vsix"))
        if not vsix_files:
            self.logger.warning(
                "BOB_EXTENSIONS_DIR=%s contains no .vsix files; skipping", ext_dir
            )
            return
        base = self._bob_config_base
        await self.exec_as_agent(
            environment, command=f"mkdir -p {shlex.quote(base)}/extensions"
        )
        for vsix in vsix_files:
            # Upload DIRECTLY to the final path in the writable config base.
            # /tmp is hostile in some images (risk-scorer-replay: uploads are
            # root-owned and unreadable by the non-root agent user; sticky-bit
            # /tmp blocks mv with EPERM) — never route seeding through /tmp.
            dest = f"{base}/extensions/{vsix.name}"
            await self._upload_agent_owned_file(environment, vsix, dest)
            await self._chmod_readable(environment, dest)
            await self.exec_as_agent(
                environment,
                command=f"ls -la {shlex.quote(dest)}",
            )
            self.logger.info("[bob-agent] seeded extension %s", vsix.name)
        # Non-fatal listing for the install logs.
        await self.exec_as_agent(
            environment,
            command='export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; '
            "bob extension list 2>&1 || true",
        )

    # -- skills -------------------------------------------------------------

    async def _install_skills(self, environment: BaseEnvironment) -> None:
        """Seed skill folders (SKILL.md + supporting files) into ~/.bob/skills/."""
        skills_dir = self._resolved_env_vars.get("BOB_SKILLS_DIR")
        if not skills_dir or not Path(skills_dir).is_dir():
            self.logger.info("BOB_SKILLS_DIR unset/missing; skipping skills")
            return
        seeded: list[str] = []
        base = shlex.quote(self._bob_config_base)
        for skill_md in sorted(Path(skills_dir).glob("*/SKILL.md")):
            skill_root = skill_md.parent
            q_skill = shlex.quote(skill_root.name)
            for local in [p for p in skill_root.rglob("*") if p.is_file()]:
                rel_parts = local.relative_to(skill_root).parts
                # The config base is an absolute path resolved at install
                # time; each dynamic segment below it is quoted individually.
                dest_dir = f"{base}/skills/{q_skill}"
                if len(rel_parts) > 1:
                    dest_dir += "/" + "/".join(
                        shlex.quote(p) for p in rel_parts[:-1]
                    )
                dest_file = f"{dest_dir}/{shlex.quote(rel_parts[-1])}"
                # mkdir first, then upload DIRECTLY to the final path
                # (never through /tmp — hostile in some images).
                await self.exec_as_agent(
                    environment,
                    command=f"mkdir -p {dest_dir}",
                )
                await self._upload_agent_owned_file(
                    environment, local, dest_file
                )
                await self._chmod_readable(environment, dest_file)
            seeded.append(skill_root.name)
        if seeded:
            self.logger.info("[bob-agent] seeded skills: %s", ", ".join(seeded))
            await self.exec_as_agent(
                environment,
                command=(
                    f"find {base}/skills -name SKILL.md 2>/dev/null | "
                    "sort || true"
                ),
            )

    async def _install_bob_settings(self, environment: BaseEnvironment) -> None:
        """Write ~/.bob/settings/settings.json.

        - ``approval.allowed_permissions=["skill"]``: headless skill activation.
        - ``experiments.webSearch`` + ``experiments.webFetch`` (when
          ``enable_search``): Bob's NATIVE web tools. Server-side via Bob's
          API (entitled by BOB_API_KEY, spend in session_costs). Verified
          live 2026-11-12.
        """
        settings: dict[str, Any] = {
            "approval": {"allowed_permissions": ["skill"]}
        }
        if self._flag("enable_search"):
            settings["experiments"] = {"webFetch": True, "webSearch": True}
        with tempfile.TemporaryDirectory(prefix="bob-agent-settings-") as tmp:
            local_path = Path(tmp) / "settings.json"
            local_path.write_text(json.dumps(settings, indent=2))
            # Upload directly into the writable config base (not /tmp).
            new_path = f"{self._bob_config_base}/settings/settings.json.new"
            await self._upload_agent_owned_file(
                environment, local_path, new_path
            )
        await self._chmod_readable(environment, new_path)
        settings_path = f"{self._bob_config_base}/settings/settings.json"
        await self.exec_as_agent(
            environment,
            command=(
                "set -euo pipefail; "
                f"mkdir -p {shlex.quote(self._bob_config_base)}/settings; "
                f"if [ -f {shlex.quote(settings_path)} ]; then "
                "  python3 - <<'PY' 2>/dev/null || "
                f"cp {shlex.quote(new_path)} {shlex.quote(settings_path)}\n"
                "import json\n"
                f"p = {settings_path!r}\n"
                "n = " + repr(new_path) + "\n"
                "d = json.load(open(p))\n"
                "want = json.load(open(n))\n"
                "for k, v in want.items():\n"
                "    if isinstance(v, dict) and isinstance(d.get(k), dict):\n"
                "        d[k].update(v)\n"
                "    else:\n"
                "        d[k] = v\n"
                "json.dump(d, open(p, 'w'), indent=2)\n"
                "PY\n"
                f"else cp {shlex.quote(new_path)} {shlex.quote(settings_path)}; fi; "
                f"chmod 600 {shlex.quote(settings_path)}; "
                f"rm -f {shlex.quote(new_path)}; "
                f"cat {shlex.quote(settings_path)}"
            ),
        )

    # ------------------------------------------------------------------ #
    # run                                                                  #
    # ------------------------------------------------------------------ #

    def _agent_env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        for key in self.AUTH_ENV_KEYS:
            val = self._get_env(key)
            if val:
                env[key] = val
        # Agent-side V8 heap cap so Node GCs instead of growing into the
        # task container's cgroup OOM killer. Does not touch task resources.
        heap_mb = self._flag("node_heap_mb")
        if heap_mb:
            env["NODE_OPTIONS"] = f"--max-old-space-size={int(heap_mb)}"  # type: ignore[arg-type]
        return env

    def _flag(self, key: str) -> Any:
        return self._resolved_flags.get(key)

    def _auto_mode(self, instruction: str) -> str:
        """Locked per-task premium-package mode selection (mode=auto).

        Applies MODE_AUTO_RULES to the task instruction; falls back to the
        default `agent` mode. The decision (and which rule matched, if any)
        is written to the trial logs for auditability.
        """
        import re

        chosen, because = "agent", "no premium-package rule matched"
        for mode_slug, description, pattern in self.MODE_AUTO_RULES:
            m = re.search(pattern, instruction, re.IGNORECASE)
            if m:
                chosen, because = mode_slug, (
                    f"matched {description} on {m.group(0)!r}"
                )
                break
        try:
            self.logs_dir.mkdir(parents=True, exist_ok=True)
            (self.logs_dir / "mode-decision.txt").write_text(
                f"mode={chosen}\nreason={because}\n"
            )
        except Exception as exc:  # noqa: BLE001 - logging must not fail the run
            self.logger.debug("Could not write mode-decision.txt: %s", exc)
        self.logger.info("[bob-agent] mode=auto -> %s (%s)", chosen, because)
        return chosen

    # General workflow briefing prepended to each instruction.
    BRIEFING = (
        "--- AGENT BRIEFING (from your harness; read before the task) ---\n"
        "Context: you are completing a benchmark task that will be verified "
        "automatically. The verifier checks ONLY concrete artifacts (files, "
        "outputs, exit codes) against exact expected paths, formats, and "
        "values. Partial or almost-correct work scores ZERO. There is no "
        "credit for effort.\n\n"
        "Method, in this order:\n"
        "1. Read the task below completely. List every required deliverable: "
        "exact file paths, filenames, formats, schemas, and values.\n"
        "2. Locate the task's own tests/checker/verifier scripts (look for "
        "tests/, check*.py, verify*, run_tests*, grading scripts, README "
        "notes about validation) and READ THEM BEFORE implementing. They "
        "define exactly what correct output looks like.\n"
        "3. Implement incrementally. Where possible, run the task's checker "
        "yourself mid-task (never modifying it) and fix what fails.\n"
        "4. Final pass before finishing: confirm every deliverable exists "
        "at its exact path in the exact format, and re-run the full "
        "validation once more.\n\n"
        "Rules: never modify or weaken tests/graders; never fabricate "
        "outputs; use web search for unfamiliar library APIs or errors; "
        "keep working until everything is verified.\n"
        "--- TASK ---\n"
    )

    # Optional category hints (keyword-matched, general strategies only).
    CATEGORY_HINTS: Any = [
        (
            "science/data",
            r"\b(genom|proteom|spectr|crystallograph|cheminform|molecul|"
            r"assay|bioinform|gaussian|fit|regress|dataset)\b",
            "For science/data tasks: inspect data formats and units before "
            "computing; validate on a small sample first; write intermediate "
            "results to disk so partial progress survives.",
        ),
        (
            "simulation/optimization",
            r"\b(simulat|optimi[sz]|schedul|rout|solver|converg|parameter)"
            r"\b",
            "For simulation/optimization tasks: establish a working baseline "
            "BEFORE optimizing; print objective values at every iteration; "
            "know the exact acceptance threshold from the checker and "
            "target it explicitly.",
        ),
        (
            "multi-service",
            r"\b(service|api|database|redis|postgres|mysql|backend|endpoint)"
            r"\b",
            "For multi-service tasks: enumerate all running services and "
            "their ports first; understand what each provides before "
            "changing anything; check service logs when things fail.",
        ),
        (
            "ui/web",
            r"\b(react|next\.?js|frontend|webpage|html|css|browser|layout)"
            r"\b",
            "For UI/web tasks: reproduce the exact expected DOM/visual "
            "structure; check the task's test scripts for the precise "
            "selectors/metrics being measured.",
        ),
    ]

    def _briefing_for(self, instruction: str) -> str:
        """Build the pre-task briefing (universal + category hint)."""
        text = self.BRIEFING
        import re

        for _label, pattern, hint in self.CATEGORY_HINTS:
            if re.search(pattern, instruction, re.IGNORECASE):
                text += f"\nTask-type hint ({_label}): {hint}\n"
                break
        return text + instruction

    @override
    @with_prompt_template
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        env = self._agent_env()
        if not env.get("BOB_API_KEY"):
            raise RuntimeError(
                "BOB_API_KEY is missing. Pass it via "
                "`--ae BOB_API_KEY=$BOB_API_KEY` or `--env-file .env`. "
                "Create an Inference-scope key at https://bob.ibm.com."
            )

        parts: list[str] = ["bob", "run", "--format", "json", "--trust", "--accept-license"]
        # --config-dir is passed ONLY on hostile-HOME images (fallback
        # tiers). Root cause #10: --config-dir also pins bob's WORKSPACE,
        # blocking bob's file tools from the task directory ("outside the
        # workspace (/root/.bob)") — verified on 2026-11-12: without the
        # flag, bob reads task files fine and the workspace defaults to the
        # CWD. On normal images the assets are seeded into $HOME/.bob (the
        # default config dir), so the flag is unnecessary AND harmful.
        # (--workspace was tested and does NOT lift the block; removed.)
        config_base = getattr(self, "_bob_config_base", None)
        config_default = getattr(self, "_bob_config_default", True)
        if config_base and not config_default:
            parts += ["--config-dir", shlex.quote(str(config_base))]
        mode = self._flag("mode")
        if mode == "auto":
            mode = self._auto_mode(instruction)
        if mode:
            parts += ["--mode", shlex.quote(str(mode))]
        max_turns = self._flag("max_turns")
        if max_turns:
            parts += ["--max-turns", str(int(max_turns))]  # type: ignore[arg-type]
        max_cost = self._flag("max_cost")
        if max_cost:
            parts += ["--max-cost", str(max_cost)]
        if self._flag("disable_mcp"):
            parts += ["--disable-mcp"]
        if self._flag("disable_subagents"):
            parts += ["--disable-subagents"]
        if self._flag("disable_tool_groups"):
            parts += ["--disable-tool-groups", shlex.quote(str(self._flag("disable_tool_groups")))]
        team_id = self._flag("team_id") or env.get("BOB_TEAM_ID")
        if team_id:
            parts += ["--team-id", shlex.quote(str(team_id))]
        bob_cmd = " ".join(parts)

        self.logs_dir.mkdir(parents=True, exist_ok=True)
        briefed = self._briefing_for(instruction)
        (self.logs_dir / "instruction.md").write_text(instruction)
        (self.logs_dir / "briefed-instruction.md").write_text(briefed)

        config_base = str(getattr(self, "_bob_config_base", "$HOME/.bob"))
        with tempfile.TemporaryDirectory(prefix="bob-agent-") as tmp:
            local_path = Path(tmp) / "instruction.md"
            local_path.write_text(briefed)
            # Instruction + bob's result/stderr all live in the writable
            # config base — /tmp is hostile in some images (unreadable
            # uploads, sticky-bit EPERM).
            await environment.upload_file(
                local_path, f"{config_base}/bob-instruction.md"
            )
        # Uploaded instruction must be readable by the (possibly non-root)
        # agent user — same hostile-image issue as the seeding uploads.
        await self.exec_as_root(
            environment,
            command=f"chmod 644 {shlex.quote(config_base)}/bob-instruction.md",
        )
        base = shlex.quote(config_base)
        instr_path = f"{base}/bob-instruction.md"
        result_path = f"{base}/bob-result.json"
        stderr_path = f"{base}/bob-stderr.log"

        self.logger.info("Running %s (max_turns=%s)", bob_cmd, max_turns)
        # No pipes: under `set -o pipefail` an early-closing `head` would
        # SIGPIPE-kill bob/tee and misreport success as failure.
        # stderr-follows/stderr-ends markers: bob's stderr gets echoed into
        # THIS command's stdout, so when bob exits non-zero the exception
        # record (which embeds stdout) contains bob's actual error message.
        result = await self.exec_as_agent(
            environment,
            command=(
                "set -o pipefail; "
                'export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"; '
                f"{bob_cmd} < {instr_path} > {result_path} 2>{stderr_path}; "
                'RC=$?; echo "[bob-agent] bob exit: $RC"; '
                f"tail -c 3000 {result_path} 2>/dev/null || true; "
                "echo; echo '[bob-agent] stderr-follows'; "
                f"tail -c 3000 {stderr_path} 2>/dev/null || true; "
                "echo '[bob-agent] stderr-ends'; "
                "exit $RC"
            ),
            env=env,
        )

        raw_json = ""
        try:
            dump = await self.exec_as_agent(
                environment,
                command=f"cat {result_path} 2>/dev/null || true",
                env=env,
            )
            raw_json = (dump.stdout or "").strip()
        except Exception as exc:  # noqa: BLE001 - logs must not fail the trial
            self.logger.debug("Could not read bob result: %s", exc)

        if raw_json:
            (self.logs_dir / "bob-result.json").write_text(raw_json)
            self._populate_context_from_json(raw_json, context)
        else:
            (self.logs_dir / "bob-stdout.txt").write_text(result.stdout or "")

        try:
            err = await self.exec_as_agent(
                environment,
                command=f"cat {stderr_path} 2>/dev/null || true",
                env=env,
            )
            if err.stdout:
                (self.logs_dir / "bob-stderr.log").write_text(err.stdout)
        except Exception as exc:  # noqa: BLE001
            self.logger.debug("Could not read bob stderr: %s", exc)

    def _populate_context_from_json(self, raw_json: str, context: AgentContext) -> None:
        """Best-effort token/cost accounting from ``bob run --format json``."""
        try:
            payload: Any = None
            try:
                payload = json.loads(raw_json)
            except json.JSONDecodeError:
                for line in reversed(raw_json.splitlines()):
                    line = line.strip()
                    if line.startswith("{"):
                        try:
                            payload = json.loads(line)
                            break
                        except json.JSONDecodeError:
                            continue
            if not isinstance(payload, dict):
                return
            stats = payload.get("stats", payload)
            if not isinstance(stats, dict):
                return
            if stats.get("input_tokens") is not None:
                context.n_input_tokens = int(stats["input_tokens"])
            if stats.get("output_tokens") is not None:
                context.n_output_tokens = int(stats["output_tokens"])
            if stats.get("cache_read_tokens") is not None:
                context.n_cache_tokens = int(stats["cache_read_tokens"])
            if stats.get("session_costs") is not None:
                meta = dict(context.metadata or {})
                meta["bob_session_costs"] = stats["session_costs"]
                meta["bob_task_id"] = stats.get("task_id")
                meta["bob_tool_calls"] = stats.get("tool_calls")
                context.metadata = meta
            if payload.get("last_message"):
                (self.logs_dir / "bob-last-message.md").write_text(
                    str(payload["last_message"])
                )
        except Exception as exc:  # noqa: BLE001 - accounting must not fail trials
            self.logger.debug("Could not parse bob JSON stats: %s", exc)

    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        return
