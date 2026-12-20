#!/usr/bin/env python3
"""Docs check: rules in AGENTS.md files, the commit-message blocks that go
with them, ratchet numbers, and the scope-review record.

Rule line (one line in an AGENTS.md):

    - <area>.R<n> <one sentence: where, what must hold> [lint: <check>] | [review] (<source>)

Three kinds of line may hang under a rule (indented, directly under it). None
carries a review date:

      - existing: <the plan that holds the code older than the rule, and the condition on which it is gone>
      - exception: <what> (approved: <who> <YYYY-MM-DD>; <plan or issue that ends it>)
      - scope: <where the rule stops> (<source>)

An `existing:` line covers no new code; the scope reviewer reads it with the rule.
A `scope:` line is part of the rule: adding, changing or deleting one is a rule change.

Commit-message lines (read from every commit in <base>..HEAD):

    Rules-read:
    - <id>: applies; <how the change keeps it>
    - <id>: n/a; <why>
    Raises: <number> <old> -> <new> - <reason>
    Rules-removed: <id> - <reason>

Everything project-specific comes from the repo's config file,
`.agent-protocols/docs-check.json` (see `DEFAULTS`). Run it from inside the
repo on a committed tree; `--base` defaults to `origin/main`.

Subcommands:
  tags                 rule and exception lines are well formed; ids unique; [lint: X] resolves
  paths                every backquoted path in a rule, exception or routing row exists (a URL
                       route such as `/v1/items`, and a path right after a repo name that
                       `repo_name_pattern` matches, are not paths of this repo and are skipped)
  claude-md            every CLAUDE.md is a link to, or the one-line import of, its AGENTS.md
  routes               every doc under the current-docs dir is in the root routing table
  rule-ids             no rule id at base is missing now, unless `Rules-removed:` says so
  rules-read           the commit messages account for every [review] rule on the touched paths
  numbers              ratchet numbers do not exceed their value where the branch forked from base, unless `Raises:` says so
  scope                a change that hits a trigger carries a matching scope-review record;
                       an `ask` record needs answer.md next to it (scope-review, Answering An Ask)
  gated [--log FILE]   what the merge agent must stop on, and whose answer it needs
                       (log default: SCOPE_REVIEW_LOG, then scope_review.log in the config);
                       a decision-boundary or ledger path ending in `/` covers the files under
                       it, and one inside a submodule counts when the pointer move changes it
                       (or when the submodule's history is not here to tell)
  exceptions           open exception lines and existing lines
  report --range A..B  the numbers of the measuring table
  rules-for PATH...    every rule that governs PATH (root down to the nearest AGENTS.md); a
                       malformed exception line under one of them stops it (exit 2), so a
                       reviewer is never given the rule without its exception
  generated [--write] [--block TARGET=SOURCE]...
                       each generated block (config `generated_blocks`, or --block) is, between
                       its two marker lines in TARGET, byte for byte the file SOURCE (read from
                       the working tree, so a source in a submodule needs that submodule checked
                       out); --write rewrites the blocks that differ instead of failing
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

CONFIG_PATH = ".agent-protocols/docs-check.json"
DEFAULTS: dict[str, Any] = {
    "system_prefix": "sys",
    "plans_dir": "docs/agent_plans",
    "changes_subdir": "changes",
    "archive_subdir": "archive",
    "current_docs_dir": "docs/current",
    "routing_heading": "## Read routing",
    "own_checks": {
        "incident_fixes_only": "docs-check:incident-fixes-only",
        "ratchet": "docs-check:ratchet",
    },
    "incident_only_marker": None,  # defaults to "[lint: <own_checks.incident_fixes_only>]"
    "lint_sources": [],
    "ratchets": {},
    "decision_boundary_paths": [],
    "ledger_paths": [],
    "placement_questions": None,
    "scope_review": {},
    # A regex for a repo name: "<repo> `path`" names a path in that repo, not checked here.
    "repo_name_pattern": None,
    # [{"target": "AGENTS.md", "source": "<path of the one source>"}]: blocks a program copies in (`generated`).
    "generated_blocks": [],
    # {"<rule id>": ["<glob>", ...]}: a rule also governs these paths outside its AGENTS.md directory.
    "rule_paths": {},
}
RATCHET_KINDS = {"file_lines", "glob_count", "regex_lines", "dirs_without_agents_md"}
VERDICTS = ("go", "cut", "ask", "no")

RULE = re.compile(
    r"^- (?P<id>[a-z][a-z0-9_]*\.R\d+) (?P<text>.+?) "
    r"(?P<tag>\[lint: [^\]]+\]|\[review\]) \((?P<source>.+)\)\s*$"
)
RULE_LIKE = re.compile(r"^- (?P<id>[a-z][a-z0-9_]*\.R\d+)\b")
EXC = re.compile(
    r"^\s+- exception: (?P<what>.+?) \(approved: (?P<who>\S+) (?P<on>\d{4}-\d\d-\d\d); "
    r"(?P<ref>(?!.*\breview:)[^)]+)\)\s*$"
)
EXC_LIKE = re.compile(r"^\s+- exception:")
EXISTING = re.compile(r"^\s+- existing: (?P<what>\S.*?)\s*$")
EXISTING_LIKE = re.compile(r"^\s+- existing:")
SCOPE = re.compile(r"^\s+- scope: (?P<what>\S.*?) \((?P<source>[^)]*[^)\s][^)]*)\)\s*$")
SCOPE_LIKE = re.compile(r"^\s+- scope:")
# How each line under a rule must read; the error texts quote these.
FORMS = {
    "exception": "`- exception: <what> (approved: <who> <date>; <plan or issue that ends it>)`, with no review date",
    "existing": "`- existing: <the plan and the condition on which the older code is gone>`",
    "scope": "`- scope: <where the rule stops> (<source>)`",
}
RULE_ID = r"[a-z][a-z0-9_]*\.R\d+"
MASTER = "the master (ledger entry) or the human"
HUMAN = "the human"


class ConfigError(Exception):
    pass


def load_config(root: Path, path: str | None = None) -> dict[str, Any]:
    cfg_file = Path(path) if path else root / CONFIG_PATH
    data: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{cfg_file}: not valid JSON: {exc}") from exc
    elif path:
        raise ConfigError(f"{cfg_file}: no such config file")
    cfg = {**DEFAULTS, **data}
    cfg["own_checks"] = {**DEFAULTS["own_checks"], **data.get("own_checks", {})}
    if not cfg["incident_only_marker"]:
        cfg["incident_only_marker"] = f"[lint: {cfg['own_checks']['incident_fixes_only']}]"
    for name, spec in cfg["ratchets"].items():
        if spec.get("kind") not in RATCHET_KINDS:
            raise ConfigError(f"ratchet {name}: kind is one of {sorted(RATCHET_KINDS)}")
    for src in cfg["lint_sources"]:
        if src.get("kind") not in {"toml_list", "regex"}:
            raise ConfigError("lint source: kind is toml_list or regex")
    return cfg


def git_root(cwd: Path) -> Path:
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True)
    if out.returncode != 0:
        raise ConfigError(f"{cwd}: not inside a git repository")
    return Path(out.stdout.strip())


def glob_match(path: str, pattern: str) -> bool:
    """Segment-wise fnmatch: `*` stays inside one directory, `**` spans any number."""
    def rec(p: list[str], g: list[str]) -> bool:
        if not g:
            return not p
        if g[0] == "**":
            return any(rec(p[i:], g[1:]) for i in range(len(p) + 1))
        return bool(p) and fnmatch.fnmatchcase(p[0], g[0]) and rec(p[1:], g[1:])
    return rec(path.split("/"), pattern.split("/"))


class Repo:
    def __init__(self, root: Path, cfg: dict[str, Any], base: str = "origin/main"):
        self.root, self.cfg, self.base = root, cfg, base
        self._cache: dict[Any, Any] = {}

    @property
    def fork(self) -> str:
        """Where the change started: the merge base of the base and HEAD. Everything the checks
        compare against is read here, not at the base tip, so a base that moved on after the
        branch was cut (another PR merged) cannot make an untouched number or rule look changed.
        With no common history visible (a shallow clone) it stops: the base tip would be the wrong
        stand-in and could hide a real change."""
        if "fork" not in self._cache:
            out = subprocess.run(["git", "merge-base", self.base, "HEAD"], cwd=self.root,
                                 capture_output=True, text=True)
            if out.returncode != 0 or not out.stdout.strip():
                raise ConfigError(f"no merge base of {self.base} and HEAD; fetch enough history (git fetch --unshallow)")
            self._cache["fork"] = out.stdout.strip()
        return self._cache["fork"]

    # git access -----------------------------------------------------------
    def git(self, *args: str) -> str:
        out = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        if out.returncode != 0:
            raise ConfigError(f"git {' '.join(args)}: {out.stderr.strip()}")
        return out.stdout

    def show(self, ref: str | None, path: str) -> str | None:
        if ref is None:
            p = self.root / path
            return p.read_text(encoding="utf-8") if p.is_file() else None
        out = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=self.root, capture_output=True, text=True)
        return out.stdout if out.returncode == 0 else None

    def tracked(self, ref: str | None) -> list[str]:
        key = ("tracked", ref)
        if key not in self._cache:
            if ref is None:
                files = [f for f in self.git("ls-files", "-z").split("\0") if f]
                self._cache[key] = [f for f in files if (self.root / f).exists() or (self.root / f).is_symlink()]
            else:
                self._cache[key] = [f for f in self.git("ls-tree", "-r", "-z", "--name-only", ref).split("\0") if f]
        return self._cache[key]

    def agents_files(self, ref: str | None) -> dict[str, str]:
        key = ("agents", ref)
        if key not in self._cache:
            self._cache[key] = {
                n: self.show(ref, n) or "" for n in self.tracked(ref) if PurePosixPath(n).name == "AGENTS.md"
            }
        return self._cache[key]

    def message(self) -> str:
        """The messages of every commit in base..HEAD (one commit at READY; a merge commit on a PR checkout)."""
        if "message" not in self._cache:
            self._cache["message"] = self.git("log", "--format=%B", f"{self.base}..HEAD")
        return self._cache["message"]

    def name_status(self) -> list[tuple[str, str]]:
        """(status, path) for the change base...HEAD; a rename gives its new path."""
        if "ns" not in self._cache:
            rows = []
            for line in self.git("diff", "--name-status", "-M", f"{self.base}...HEAD").splitlines():
                parts = line.split("\t")
                rows.append((parts[0], parts[-1]))
            self._cache["ns"] = rows
        return self._cache["ns"]

    def changed(self) -> list[str]:
        return [p for _, p in self.name_status()]

    def changed_any_side(self) -> list[str]:
        """Every path the change adds, edits or removes, both sides of a rename."""
        return [p for p in self.git("diff", "--name-only", "--no-renames", f"{self.base}...HEAD").splitlines() if p]

    def added(self) -> list[str]:
        return [p for p in self.git("diff", "--name-only", "--no-renames", "--diff-filter=A", f"{self.base}...HEAD").splitlines() if p]

    # rules ------------------------------------------------------------------
    @staticmethod
    def parse(files: dict[str, str]) -> tuple[list[dict], list[dict]]:
        rules: list[dict] = []
        exceptions: list[dict] = []
        for name, text in files.items():
            last = None
            for no, line in enumerate(text.splitlines(), 1):
                m = RULE.match(line)
                if m:
                    last = m["id"]
                    rules.append({"file": name, "line": no, **m.groupdict()})
                    continue
                m = RULE_LIKE.match(line)
                if m:
                    last = m["id"]
                    rules.append({"file": name, "line": no, "id": last, "bad": line.strip()})
                    continue
                if EXC_LIKE.match(line):
                    e = EXC.match(line)
                    fields = e.groupdict() if e else {"bad": line.strip()}
                    exceptions.append({"file": name, "line": no, "rule": last, "kind": "exception", **fields})
                elif EXISTING_LIKE.match(line):
                    e = EXISTING.match(line)
                    fields = e.groupdict() if e else {"bad": line.strip()}
                    exceptions.append({"file": name, "line": no, "rule": last, "kind": "existing", **fields})
                elif SCOPE_LIKE.match(line):
                    e = SCOPE.match(line)
                    fields = e.groupdict() if e else {"bad": line.strip()}
                    exceptions.append({"file": name, "line": no, "rule": last, "kind": "scope", **fields})
                else:
                    last = None  # an exception sits directly under its rule or another exception
        return rules, exceptions

    def rules(self, ref: str | None) -> list[dict]:
        return self.parse(self.agents_files(ref))[0]

    def chain(self, path: str, ref: str | None = None) -> list[str]:
        """AGENTS.md files at REF from the root down to the directory of PATH (PATH itself
        when it is a directory)."""
        tracked = self.tracked(ref)
        p = path.strip("/")
        is_dir = path.endswith("/") or any(f.startswith(p + "/") for f in tracked)
        parts = PurePosixPath(p).parts if is_dir else PurePosixPath(p).parts[:-1]
        names = set(tracked)
        return [c for c in ("/".join([*parts[:i], "AGENTS.md"]) for i in range(len(parts) + 1)) if c in names]

    def rule_paths(self, ref: str | None) -> dict[str, list[str]]:
        """Config `rule_paths` at REF (the working tree's config for None), so a change that drops
        a mapping still answers for the rule that governed the file at the fork point."""
        if ref is None:
            return self.cfg["rule_paths"]
        text = self.show(ref, CONFIG_PATH)
        return json.loads(text).get("rule_paths", {}) if text else {}

    def path_rules(self, path: str, ref: str | None = None) -> list[tuple[str, dict, list[dict]]]:
        """(AGENTS.md, rule, its exception lines) for every rule that governs PATH at REF: the
        rules of its AGENTS.md chain, then those config `rule_paths` extends to it. Malformed
        lines under a rule come along (with `bad`); the caller decides what to do with them."""
        files = self.agents_files(ref)
        out = []
        for name in self.chain(path, ref):
            rs, es = self.parse({name: files.get(name, "")})
            out.extend((name, r, [e for e in es if e["rule"] == r["id"]])
                       for r in rs if "bad" not in r)
        mapped = {rid for rid, globs in self.rule_paths(ref).items() if any(glob_match(path, g) for g in globs)}
        mapped -= {r["id"] for _, r, _ in out}
        if mapped:
            rs, es = self.parse(files)
            out.extend((r["file"], r, [e for e in es if e["file"] == r["file"] and e["rule"] == r["id"]])
                       for r in rs if r["id"] in mapped and "bad" not in r)
        return out

    def governing(self, paths: list[str], only_review: bool = False, ref: str | None = None) -> dict[str, str]:
        out: dict[str, str] = {}
        for path in paths:
            for name, r, _ in self.path_rules(path, ref):
                if not only_review or r["tag"] == "[review]":
                    out[r["id"]] = name
        return out

    def touched_governing(self, only_review: bool = False) -> dict[str, str]:
        """Rules that govern the change: the AGENTS.md chains of every touched path (both
        sides of a rename, deleted paths included) at HEAD, plus those at base, so a rule
        whose directory the change deletes still counts."""
        paths = self.changed_any_side()
        out = self.governing(paths, only_review)
        for rid, name in self.governing(paths, only_review, self.fork).items():
            out.setdefault(rid, f"{name} at {self.base}")
        return out

    def rules_for_lines(self, paths: list[str], ref: str | None = None) -> list[tuple[str, list[str]]]:
        out = []
        for path in paths:
            lines = []
            for name, r, es in self.path_rules(path, ref):
                lines.append(f"{r['id']:9} {r['text']} {r['tag']} ({r['source']})   <- {name}")
                for e in es:
                    if "bad" in e:
                        # A malformed exception line at HEAD stops the listing: dropped quietly, the
                        # reviewer would not see the exception and would ask for it again. At the fork
                        # point it is skipped: a line still bad on main is bad at HEAD too (and stops
                        # there) unless this change fixes it, and the fixing change must not be blocked
                        # by the old copy. Malformed existing:/scope: lines are skipped as before.
                        if e["kind"] == "exception" and ref is None:
                            raise ConfigError(
                                f"{e['file']}:{e['line']}: the exception line under {r['id']} is malformed, "
                                f"so a reviewer would not see it. It must read {FORMS['exception']}. "
                                f"The line: {e['bad']}")
                        continue
                    if e["kind"] == "existing":
                        lines.append(f"{'':9}   existing: {e['what']}")
                    elif e["kind"] == "scope":
                        lines.append(f"{'':9}   scope: {e['what']} ({e['source']})")
                    else:
                        lines.append(f"{'':9}   exception: {e['what']} (approved: {e['who']} {e['on']}; "
                                     f"{e['ref']})")
            out.append((path, lines))
        return out

    def existing_checks(self) -> set[str]:
        names = set(self.cfg["own_checks"].values())
        for src in self.cfg["lint_sources"]:
            text = self.show(None, src["file"])
            if text is None:
                continue
            prefix = src.get("prefix", "")
            if src["kind"] == "toml_list":
                node: Any = tomllib.loads(text)
                for part in src["table"].split("."):
                    node = node.get(part, {}) if isinstance(node, dict) else {}
                items = node.values() if isinstance(node, dict) else node
                for item in items:
                    if isinstance(item, dict):
                        value = item.get(src.get("key", "name")) or item.get(src.get("fallback_key", "name"))
                        if value:
                            names.add(prefix + str(value))
            else:
                for found in re.findall(src["pattern"], text, re.M):
                    names.add(prefix + (found if isinstance(found, str) else found[0]))
        return names

    def gitlink(self, ref: str, path: str) -> str | None:
        """The commit a submodule at PATH points to at REF, or None when PATH is no submodule there."""
        out = subprocess.run(["git", "ls-tree", ref, "--", path], cwd=self.root, capture_output=True, text=True)
        fields = out.stdout.split()
        return fields[2] if out.returncode == 0 and len(fields) >= 3 and fields[0] == "160000" else None

    def path_changed(self, path: str, touched: list[str] | set[str]) -> bool:
        """Whether the change touches PATH: the file itself, any file under it when it ends in
        `/`, or, when PATH lies inside a submodule whose pointer moved, any file under PATH
        between the two pointers. A submodule whose history is not here counts as changed."""
        if path in touched or (path.endswith("/") and any(t.startswith(path) for t in touched)):
            return True
        for sub in touched:
            if not path.startswith(sub.rstrip("/") + "/"):
                continue
            fork = self.fork
            old, new = self.gitlink(fork, sub), self.gitlink("HEAD", sub)
            if old is None and new is None:
                continue
            if old is None or new is None:
                return True
            rel = path[len(sub.rstrip("/")) + 1:]
            out = subprocess.run(["git", "-C", sub, "diff", "--name-only", old, new, "--", rel or "."],
                                 cwd=self.root, capture_output=True, text=True)
            if out.returncode != 0 or out.stdout.strip():
                return True
        return False

    # numbers ----------------------------------------------------------------
    def measure(self, ref: str | None) -> dict[str, int]:
        files = self.tracked(ref)
        out: dict[str, int] = {}
        for name, spec in self.cfg["ratchets"].items():
            kind = spec["kind"]
            if kind == "file_lines":
                text = self.show(ref, spec["file"])
                if text is not None:
                    out[name] = len(text.splitlines())
            elif kind == "glob_count":
                exclude = set(spec.get("exclude", []))
                out[name] = sum(1 for f in files if f not in exclude and glob_match(f, spec["glob"]))
            elif kind == "regex_lines":
                text = self.show(ref, spec["file"])
                if text is not None:
                    out[name] = count_regex_lines(text, spec["pattern"], spec.get("start"), spec.get("end"))
            elif kind == "dirs_without_agents_md":
                d = spec["dir"].strip("/")
                depth = len(PurePosixPath(d).parts)
                fileset = set(files)
                tops = {PurePosixPath(f).parts[depth] for f in files
                        if f.startswith(d + "/") and len(PurePosixPath(f).parts) > depth + 1}
                if any(f.startswith(d + "/") for f in files):
                    out[name] = sum(1 for t in tops if f"{d}/{t}/AGENTS.md" not in fileset)
        return out

    def raises(self) -> list[tuple[str, int, int, bool]]:
        """(name, at base, now, declared) for every number above its value at base."""
        before, now = self.measure(self.fork), self.measure(None)
        declared = {k: (int(a), int(b)) for k, a, b in
                    re.findall(r"^Raises: (\S+) (\d+) -> (\d+) - \S", self.message(), re.M)}
        return [(k, before[k], v, declared.get(k) == (before[k], v))
                for k, v in now.items() if k in before and v > before[k]]

    # rule changes -----------------------------------------------------------
    def rule_changes(self) -> list[str]:
        """Ids whose rule line was added, removed or reworded, under which an exception
        or an `existing:` line was added or changed, or under which a `scope:` line was
        added, changed or deleted. An exception or existing line that is only deleted (it
        ended) is not a change: the rule is back to what was decided. A deleted `scope:`
        line widens the rule, so it is one."""
        if "rule_changes" in self._cache:
            return self._cache["rule_changes"]
        r0, e0 = self.parse(self.agents_files(self.fork))
        r1, e1 = self.parse(self.agents_files(None))
        def line(r: dict) -> tuple:
            return (r.get("text"), r.get("tag"), r.get("source"), r.get("bad"))
        t0, t1 = {r["id"]: line(r) for r in r0}, {r["id"]: line(r) for r in r1}
        ids = {i for i in set(t0) | set(t1) if t0.get(i) != t1.get(i)}
        def key(e: dict) -> tuple:
            return (e["rule"], e["kind"], e.get("what", e.get("bad")), e.get("who"), e.get("on"), e.get("ref"),
                    e.get("source"))
        old = {key(e) for e in e0}
        ids |= {e["rule"] for e in e1 if e["rule"] and key(e) not in old}
        new = {key(e) for e in e1}
        ids |= {e["rule"] for e in e0 if e["kind"] == "scope" and e["rule"] and key(e) not in new}
        self._cache["rule_changes"] = sorted(ids)
        return self._cache["rule_changes"]

    def rule_moves(self) -> list[str]:
        """Ids whose line is unchanged but now sits in another AGENTS.md. A whole file that
        only moved with its directory (old file gone, new file new, same rule ids) is a
        rename, not a move."""
        f0, f1 = self.agents_files(self.fork), self.agents_files(None)
        r0, r1 = self.parse(f0)[0], self.parse(f1)[0]
        w0 = {r["id"]: r["file"] for r in r0}
        w1 = {r["id"]: r["file"] for r in r1}
        ids_in = lambda rs, f: {r["id"] for r in rs if r["file"] == f}  # noqa: E731
        changed_ids = set(self.rule_changes())
        out = []
        for i, was in w0.items():
            now = w1.get(i)
            if not now or now == was or i in changed_ids:
                continue
            renamed = was not in f1 and now not in f0 and ids_in(r0, was) == ids_in(r1, now)
            if not renamed:
                out.append(f"{i} ({was} -> {now})")
        return sorted(out)

    def ended_exceptions(self) -> list[str]:
        e0 = self.parse(self.agents_files(self.fork))[1]
        e1 = self.parse(self.agents_files(None))[1]
        now = {(e["rule"], e["kind"], e.get("what", e.get("bad"))) for e in e1}
        return sorted(f"{e['rule']}: {e.get('what', e.get('bad'))}" for e in e0
                      if e["kind"] == "exception" and (e["rule"], e["kind"], e.get("what", e.get("bad"))) not in now)

    def ended_existing(self) -> list[str]:
        e0 = self.parse(self.agents_files(self.fork))[1]
        e1 = self.parse(self.agents_files(None))[1]
        now = {(e["rule"], e["kind"], e.get("what", e.get("bad"))) for e in e1}
        return sorted(f"{e['rule']}: {e.get('what', e.get('bad'))[:80]}" for e in e0
                      if e["kind"] == "existing" and (e["rule"], e["kind"], e.get("what", e.get("bad"))) not in now)

    # scope ------------------------------------------------------------------
    def changes_prefix(self) -> str:
        return f"{self.cfg['plans_dir'].strip('/')}/{self.cfg['changes_subdir'].strip('/')}/"

    def triggers(self) -> list[str]:
        hits = []
        ids = self.rule_changes()
        if ids:
            hits.append(f"a rule or an exception changed ({', '.join(ids)})")
        moved = self.rule_moves()
        if moved:
            hits.append(f"a rule moved to another file ({', '.join(moved)})")
        for key, was, value, _ in self.raises():
            hits.append(f"{key} goes up ({was} -> {value})")
        prefix = self.changes_prefix()
        if any(f.startswith(prefix) and PurePosixPath(f).name == "proposal.md" for f in self.added()):
            hits.append("a new plan")
        marker = self.cfg["incident_only_marker"]
        files = self.agents_files(None)
        for status, path in self.name_status():
            if status == "R100" or PurePosixPath(path).name == "AGENTS.md":
                continue
            for name in self.chain(path):
                if marker in files.get(name, ""):
                    hits.append(f"{path} is under {name}, which is marked incident-fixes-only")
                    break
        return hits

    def records(self) -> list[tuple[str, dict[str, str], str]]:
        out = []
        prefix = self.changes_prefix()
        for rec in self.changed():
            if (not rec.startswith(prefix) or PurePosixPath(rec).name != "scope-review.md"
                    or not (self.root / rec).is_file()):
                continue
            text = (self.root / rec).read_text(encoding="utf-8")
            m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
            head = dict(re.findall(r"^(\w+): *(.*?)\s*$", m[1], re.M)) if m else {}
            out.append((rec, head, text))
        return out


def count_regex_lines(text: str, pattern: str, start: str | None, end: str | None) -> int:
    rx = re.compile(pattern)
    inside = start is None
    count = 0
    for line in text.splitlines():
        if start is not None and not inside:
            if start in line:
                inside = True
            continue
        if start is not None and end is not None and line.strip().startswith(end):
            inside = False
            continue
        if rx.search(line):
            count += 1
    return count


def sha12(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


# commands ---------------------------------------------------------------------

def emit(bad: list[str], ok: str) -> int:
    print("\n".join(bad) if bad else ok)
    return 1 if bad else 0


def cmd_rules_for(repo: Repo, paths: list[str]) -> int:
    for path, lines in repo.rules_for_lines(paths):
        print(f"[rules: {path}]")
        for line in lines:
            print(line)
    return 0


def cmd_tags(repo: Repo) -> int:
    checks, seen, bad = repo.existing_checks(), {}, []
    rs, es = repo.parse(repo.agents_files(None))
    sources = ", ".join(s["file"] for s in repo.cfg["lint_sources"]) or "no lint sources configured"
    for r in rs:
        where = f"{r['file']}:{r['line']}"
        if "bad" in r:
            bad.append(f"{where} {r['id']}: a rule line needs `[lint: <check>]` or `[review]`, then `(source)`")
            continue
        if r["id"] in seen:
            bad.append(f"{where} {r['id']}: the same id is already at {seen[r['id']]}; one rule, one place")
        seen.setdefault(r["id"], where)
        if r["tag"].startswith("[lint:"):
            name = r["tag"][len("[lint:"):-1].strip()
            if name not in checks:
                bad.append(f"{where} {r['id']}: tagged {r['tag']}, but no check of that name exists "
                           f"(looked in {sources}, and the docs check's own checks). "
                           "Restore the check, or retag the rule [review], or delete the rule.")
    bad.extend(f"{CONFIG_PATH} rule_paths: {rid} is in no AGENTS.md; map an existing rule or drop the entry"
               for rid in sorted(set(repo.cfg["rule_paths"]) - set(seen)))
    for e in es:
        label = e["kind"]
        if "bad" in e:
            article = "a" if label == "scope" else "an"
            bad.append(f"{e['file']}:{e['line']}: {article} {label} line reads {FORMS[label]}")
        elif e["rule"] is None:
            article = "a" if label == "scope" else "an"
            bad.append(f"{e['file']}:{e['line']}: {article} {label} line sits under the rule it belongs to; no rule line above this one")
    n_exc = sum(1 for e in es if e["kind"] == "exception")
    n_existing = sum(1 for e in es if e["kind"] == "existing")
    n_scope = sum(1 for e in es if e["kind"] == "scope")
    scopes = f", {n_scope} scope lines" if n_scope else ""
    return emit(bad, f"tags: ok ({len(seen)} rules, {n_exc} exceptions, {n_existing} existing lines{scopes})")


def cmd_paths(repo: Repo) -> int:
    files = set(repo.tracked(None))
    known = files | {str(p) for f in files for p in PurePosixPath(f).parents}
    bad = []
    pattern = repo.cfg.get("repo_name_pattern")
    other_repo = re.compile(rf"(?:^|[\s(])(?:{pattern}) $") if pattern else None
    for name, text in repo.agents_files(None).items():
        here = PurePosixPath(name).parent
        for no, line in enumerate(text.splitlines(), 1):
            if not (RULE_LIKE.match(line) or EXC_LIKE.match(line) or line.lstrip().startswith("| `")):
                continue
            for m in re.finditer(r"`([^`\s]+/[^`\s]*)`", line):
                quoted = m[1]
                if "://" in quoted or quoted.startswith("/") or any(c in quoted for c in "*<>{}"):
                    continue
                if other_repo and other_repo.search(line[:m.start()]):
                    continue
                p = quoted.strip("/")
                local = os.path.normpath(str(here / p))
                if not ({p, local} & known):
                    bad.append(f"{name}:{no}: `{quoted}` is named here and is not in the repo. Fix the path, or the line.")
    return emit(bad, "paths: ok")


def cmd_claude_md(repo: Repo) -> int:
    bad = []
    for name in repo.tracked(None):
        if PurePosixPath(name).name != "CLAUDE.md":
            continue
        p = repo.root / name
        if p.is_symlink():
            if PurePosixPath(os.readlink(p)).name == "AGENTS.md":
                continue
        elif p.read_text(encoding="utf-8").strip() == "@AGENTS.md":
            continue
        bad.append(f"{name}: must be a link to AGENTS.md or the single line `@AGENTS.md`; rules live in AGENTS.md only")
    return emit(bad, "claude-md: ok")


def cmd_routes(repo: Repo) -> int:
    current_dir = repo.cfg["current_docs_dir"].strip("/")
    current = {f for f in repo.tracked(None) if f.startswith(current_dir + "/") and f.endswith(".md")}
    if not current:
        print(f"routes: ok (no {current_dir}/ directory)")
        return 0
    heading = repo.cfg["routing_heading"]
    root = repo.show(None, "AGENTS.md") or ""
    section = root.split(heading, 1)[1].split("\n## ", 1)[0] if heading in root else ""
    listed = set(re.findall(r"^\| `([^`]+)` \|", section, re.M))
    bad = [f"{f}: a current doc that the routing table in AGENTS.md does not list; add a row saying when "
           f"to read it, or move the file out of {current_dir}/" for f in sorted(current - listed)]
    return emit(bad, f"routes: ok ({len(listed)} rows, {len(current)} current docs)")


def cmd_rule_ids(repo: Repo) -> int:
    before = {r["id"]: r["file"] for r in repo.rules(repo.fork)}
    after = {r["id"] for r in repo.rules(None)}
    removed = set(re.findall(rf"^Rules-removed: ({RULE_ID}) - \S", repo.message(), re.M))
    lost = sorted(set(before) - after - removed)
    bad = [f"{rid}: was in {before[rid]} at {repo.base}, is in no AGENTS.md now. Move it with its code, "
           "or add a line `Rules-removed: <id> - <reason>` to the commit message." for rid in lost]
    return emit(bad, f"rule-ids: ok ({len(before)} at {repo.base}, {len(after)} now, {len(removed)} declared removed)")


def stated_rules(message: str) -> dict[str, str]:
    stated: dict[str, str] = {}
    for block in message.split("Rules-read:")[1:]:
        for rid, word in re.findall(rf"^- ({RULE_ID}): (applies|n/a); *\S", block, re.M):
            stated[rid] = word
    return stated


def cmd_rules_read(repo: Repo) -> int:
    expected = repo.touched_governing(only_review=True)
    stated = stated_rules(repo.message())
    missing = sorted(set(expected) - set(stated))
    bad = [f"{rid} ({expected[rid]}) governs a file this change touches, and the commit message does not account "
           f"for it. Add under `Rules-read:` a line `- {rid}: applies; <how the change keeps it>` or "
           f"`- {rid}: n/a; <why>`." for rid in missing]
    return emit(bad, f"rules-read: ok ({len(expected)} review-only rules govern the touched paths, all accounted for)")


def cmd_numbers(repo: Repo) -> int:
    before, now, bad = repo.measure(repo.fork), repo.measure(None), []
    for key, was, value, declared in repo.raises():
        if declared:
            print(f"{key}: {was} at {repo.base}, {value} now, declared in the commit message. The merge agent will stop on it.")
        else:
            bad.append(f"{key}: {was} at {repo.base}, {value} now. This number only goes down. Undo the increase, "
                       f"or add a line `Raises: {key} {was} -> {value} - <reason>` to the commit message "
                       "(the merge agent then stops and asks).")
    for key, value in now.items():
        if key in before and value < before[key]:
            print(f"{key}: {before[key]} at {repo.base}, {value} now. Nothing to do: once this merges, "
                  f"{value} is the number to beat.")
    return emit(bad, f"numbers: ok {now}")


def cmd_scope(repo: Repo) -> int:
    hits = repo.triggers()
    recs = repo.records()
    if not hits:
        # An `ask` record in the diff still needs its answer, trigger or not.
        unanswered = [p for rec, head, text in recs if head.get("verdict") == "ask"
                      for p in answer_problems(repo, rec, text)]
        return emit(unanswered, "scope: no trigger, no record needed")
    if not recs:
        print("This change needs a scope review before merge, because:")
        print("\n".join(f"  - {h}" for h in hits))
        print(f"Write {repo.changes_prefix()}<name>/proposal.md, run the scope review on it "
              "(it writes scope-review.md next to it) and commit both.")
        return 1
    bad = []
    need = set(repo.touched_governing())
    for rec, head, text in recs:
        proposal = (repo.root / rec).with_name("proposal.md")
        verdict = head.get("verdict")
        if verdict == "cut":
            bad.append(f"{rec}: verdict is `cut`. Take the listed parts out of the proposal and run the review again; "
                       "only `go`, or `ask` with an answer, can merge.")
        elif verdict == "ask":
            bad.extend(answer_problems(repo, rec, text))
        elif verdict == "no":
            bad.append(f"{rec}: verdict is `no`; this change does not merge.")
        elif verdict not in VERDICTS:
            bad.append(f"{rec}: verdict is `{verdict}`; it is one of {', '.join(VERDICTS)}")
        if not proposal.is_file():
            bad.append(f"{rec}: no proposal.md next to it; the record is about a proposal")
        elif head.get("proposal_sha") != sha12(proposal.read_bytes()):
            bad.append(f"{rec}: the proposal changed after the review (proposal_sha does not match); review again")
        answered = set(re.findall(rf"^- ({RULE_ID}): \S", text, re.M))
        if need - answered:
            bad.append(f"{rec}: no line for {sorted(need - answered)}; the review must say something about every "
                       "rule that governs the touched paths")
    asks = [rec for rec, head, _ in recs if head.get("verdict") == "ask"]
    if bad:
        return emit(bad, "")
    if asks:
        print(f"scope: record present, verdict `ask` ({asks[0]}), answered in {ANSWER_FILE} next to it. The merge "
              "agent checks the answer (a cited ledger entry right before merging).")
    else:
        print(f"scope: ok ({len(hits)} trigger(s), record {recs[0][0]})")
    return 0


ANSWER_FILE = "answer.md"


def read_answer(path: Path) -> tuple[dict[str, str], str] | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        return {}, text
    return dict(re.findall(r"^(\w+): *(.*?)\s*$", m[1], re.M)), m[2]


def sys_conflicts(repo: Repo, text: str) -> list[str]:
    return [c for c in re.findall(rf"^- ({RULE_ID}): conflict", text, re.M)
            if c.startswith(repo.cfg["system_prefix"] + ".")]


def valid_date(text: str) -> bool:
    try:
        return bool(re.fullmatch(r"\d{4}-\d\d-\d\d", text)) and bool(date.fromisoformat(text))
    except ValueError:
        return False


def answer_problems(repo: Repo, rec: str, text: str) -> list[str]:
    """An `ask` merges only with an answer recorded next to the record (scope-review, Answering An Ask)."""
    path = (repo.root / rec).with_name(ANSWER_FILE)
    rel = str(PurePosixPath(rec).with_name(ANSWER_FILE))
    found = read_answer(path)
    if found is None:
        return [f"{rec}: verdict is `ask`; it merges only after the question is answered. Record the answer in "
                f"{rel} (scope-review, Answering An Ask) and commit it."]
    head, body = found
    bad = []
    if head.get("record_sha") != sha12(text.encode("utf-8")):
        bad.append(f"{rel}: record_sha does not match {rec}; the answer is for another review. Answer this one.")
    who = head.get("answered_by")
    if who not in ("human", "master"):
        bad.append(f"{rel}: answered_by is `{who}`; it is `human` or `master`")
    elif who == "master" and sys_conflicts(repo, text):
        bad.append(f"{rel}: the review names a conflict with {', '.join(sys_conflicts(repo, text))}; "
                   "only the human answers it (answered_by: human)")
    elif who == "master" and not head.get("ledger", "").strip():
        bad.append(f"{rel}: answered_by master needs `ledger: <entry id>`, the active entry that covers it")
    if not valid_date(head.get("on", "")):
        bad.append(f"{rel}: `on: <YYYY-MM-DD>`, the day of the answer, is missing")
    if not body.strip():
        bad.append(f"{rel}: no answer text; quote the human's words and where he said them, "
                   "or what the master decided under the entry")
    return bad


def cmd_gated(repo: Repo, log: str | None) -> int:
    sys_prefix = repo.cfg["system_prefix"] + "."
    items: list[str] = []
    for rid in repo.rule_changes():
        who = HUMAN if rid.startswith(sys_prefix) else MASTER
        items.append(f"rule {rid} or an exception under it changed -> needs the answer of {who}")
    for m in repo.rule_moves():
        items.append(f"rule {m} moved, wording unchanged -> needs the answer of {MASTER}")
    for key, was, value, _ in repo.raises():
        items.append(f"{key} goes up {was} -> {value} -> needs the answer of {MASTER}")
    touched = set(repo.changed_any_side())
    for label, key in (("the decision-boundary file", "decision_boundary_paths"), ("the authority ledger", "ledger_paths")):
        for path in repo.cfg[key]:
            if repo.path_changed(path, touched):
                items.append(f"{path}: {label} changed -> needs the answer of {HUMAN}")
    log = log or os.environ.get("SCOPE_REVIEW_LOG") or (repo.cfg.get("scope_review") or {}).get("log")
    logged: set[str] | None = None
    if log:
        log_path = Path(log).expanduser()
        logged = set(log_path.read_text(encoding="utf-8").split()) if log_path.is_file() else set()
    records = repo.records()
    if records and logged is None:
        items.append("scope-review records changed and no run log is set (--log, SCOPE_REVIEW_LOG or "
                     "scope_review.log in the config), so nobody checked they came from the runner -> "
                     "stop until checked with the log")
    for rec, head, text in records:
        if head.get("verdict") == "ask":
            conflicts = re.findall(rf"^- ({RULE_ID}): conflict", text, re.M)
            who = HUMAN if any(c.startswith(sys_prefix) for c in conflicts) else MASTER
            items.append(f"{rec}: verdict ask (conflict with {', '.join(conflicts) or 'no rule named'}) "
                         f"-> needs the answer of {who}")
            for label in ("Question", "Cut"):
                found = re.search(rf"^{label}: (.+)$", text, re.M)
                if found and found[1].strip().lower() != "nothing":
                    items.append(f"    {label.lower()} to answer: {found[1].strip()[:150]}")
            answer = read_answer((repo.root / rec).with_name(ANSWER_FILE))
            if answer is None:
                items.append(f"    no {ANSWER_FILE} next to it: not answered (the scope check fails)")
            else:
                a = answer[0]
                ledger = f", ledger {a['ledger']}" if a.get("ledger") else ""
                items.append(f"    answer recorded: {a.get('answered_by')} {a.get('on')}{ledger}; "
                             "check it against the human's words or the ledger entry")
        if logged is not None:
            digest = sha12(text.encode("utf-8"))
            if digest not in logged:
                items.append(f"{rec}: this record ({digest}) is not in the reviewer's run log; it was not written "
                             "by the scope-review runner -> send back to the author")
    for e in repo.ended_exceptions():
        print(f"note, no stop: an exception ended ({e})")
    for e in repo.ended_existing():
        print(f"note, no stop: an existing line ended ({e})")
    if items:
        print("gated:\n" + "\n".join(f"  - {i}" if not i.startswith("    ") else f"  {i}" for i in items))
    else:
        print("gated: nothing to stop on")
    return 0


def cmd_exceptions(repo: Repo) -> int:
    es = [e for e in repo.parse(repo.agents_files(None))[1] if "bad" not in e and e["kind"] != "scope"]
    for e in es:
        where = f"<- {e['file']}:{e['line']}"
        if e["kind"] == "existing":
            print(f"existing  {e['rule']!s:8} {e['what']}  {where}")
        else:
            print(f"exception {e['rule']!s:8} {e['what']}  (approved {e['who']} {e['on']}; {e['ref']})  {where}")
    n_exc = sum(1 for e in es if e["kind"] == "exception")
    print(f"exceptions: {n_exc} open, existing lines: {len(es) - n_exc}")
    return 0


def cmd_report(repo: Repo, rng: str) -> int:
    rs = [r for r in repo.rules(None) if "bad" not in r]
    lint = sum(1 for r in rs if r["tag"].startswith("[lint"))
    print(f"rules: {len(rs)} ({lint} program-checked, {len(rs) - lint} review-only)")
    seen: dict[str, list[int]] = {r["id"]: [0, 0] for r in rs if r["tag"] == "[review]"}
    commits = lines = 0
    for body in repo.git("log", "--format=%B%x00", rng).split("\0"):
        if "Rules-read:" not in body:
            continue
        commits += 1
        for rid, word in stated_rules(body).items():
            lines += 1
            seen.setdefault(rid, [0, 0])[0 if word == "applies" else 1] += 1
    print(f"commits with a Rules-read block in {rng}: {commits}; lines in those blocks: {lines}")
    print("review-only rule   governed a change   said applies   said n/a")
    for rid, (a, n) in sorted(seen.items()):
        print(f"{rid:18} {a + n:17} {a:14} {n:10}")
    plans = repo.cfg["plans_dir"].strip("/") + "/"
    verdicts: dict[str, int] = {}
    for f in repo.tracked(None):
        if f.startswith(plans) and PurePosixPath(f).name == "scope-review.md":
            m = re.search(r"^verdict: *(\S+)", repo.show(None, f) or "", re.M)
            v = m[1] if m else "?"
            verdicts[v] = verdicts.get(v, 0) + 1
    print(f"scope-review verdicts: {dict(sorted(verdicts.items()))}")
    print(f"measured numbers now: {repo.measure(None)}")
    return 0


def generated_markers(source: str) -> tuple[str, str]:
    return (f"<!-- generated from {source}; edit that file, then run docs_check.py generated --write -->",
            f"<!-- /generated from {source} -->")


def generated_blocks(repo: Repo, blocks: list[str] | None) -> list[tuple[str, str]]:
    if blocks:
        pairs = [b.split("=", 1) for b in blocks]
        if any(len(p) != 2 or not all(p) for p in pairs):
            raise ConfigError("--block reads TARGET=SOURCE")
        return [(t, s) for t, s in pairs]
    specs = repo.cfg["generated_blocks"]
    if not isinstance(specs, list) or not all(
            isinstance(b, dict) and all(isinstance(b.get(k), str) and b[k] for k in ("target", "source")) for b in specs):
        raise ConfigError('generated_blocks is a list of {"target": ..., "source": ...}')
    return [(b["target"], b["source"]) for b in specs]


def cmd_generated(repo: Repo, blocks: list[str] | None, write: bool) -> int:
    pairs = generated_blocks(repo, blocks)
    bad, written = [], []
    for target, source in pairs:
        src = repo.root / source
        if not src.is_file():
            bad.append(f"{source}: the source of the generated block in {target} is not here. "
                       "Check it out (in a submodule: git submodule update --init <its directory>).")
            continue
        # Bytes as they are: no newline translation, so the copy is the source byte for byte.
        body = src.read_bytes().decode("utf-8")
        if not body.endswith("\n"):
            bad.append(f"{source}: ends without a newline; the end marker line could not follow it. Add one.")
            continue
        path = repo.root / target
        text = path.read_bytes().decode("utf-8") if path.is_file() else ""
        begin, end = generated_markers(source)
        # Each marker is a whole line of its own.
        starts = [m.end() + 1 for m in re.finditer(rf"^{re.escape(begin)}$", text, re.M) if text[m.end():m.end() + 1] == "\n"]
        stops = [m.start() for m in re.finditer(rf"^{re.escape(end)}$", text, re.M)]
        if len(starts) != 1 or len(stops) != 1 or starts[0] > stops[0]:
            bad.append(f"{target}: needs one block from the line `{begin}` to the line `{end}`, each a line of its "
                       f"own (found {len(starts)} begin and {len(stops)} end lines). Put the two lines where the "
                       "block goes, then run docs_check.py generated --write.")
            continue
        start, stop = starts[0], stops[0]
        if text[start:stop] == body:
            continue
        if write:
            path.write_bytes((text[:start] + body + text[stop:]).encode("utf-8"))
            written.append(target)
            continue
        have, want = text[start:stop].split("\n"), body.split("\n")
        line = next((i for i, (a, b) in enumerate(zip(have, want)) if a != b), min(len(have), len(want)))
        at = text[:start].count("\n") + line + 1
        bad.append(f"{target}:{at}: the block generated from {source} differs from that file here. "
                   f"Do not edit the copy: edit {source}, then run docs_check.py generated --write.")
    if written:
        print("generated: rewrote " + ", ".join(written))
    return emit(bad, f"generated: ok ({len(pairs)} blocks)")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base", default="origin/main", help="the ref to compare with (default origin/main)")
    common.add_argument("--config", help=f"config file (default <repo>/{CONFIG_PATH})")
    parser = argparse.ArgumentParser(prog="docs_check.py", description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("tags", "paths", "claude-md", "routes", "rule-ids", "rules-read", "numbers", "scope"):
        sub.add_parser(name, parents=[common])
    sub.add_parser("gated", parents=[common]).add_argument("--log", help="the scope-review runner's log of record shas")
    sub.add_parser("exceptions", parents=[common])
    sub.add_parser("report", parents=[common]).add_argument("--range", required=True, help="a git range, A..B")
    sub.add_parser("rules-for", parents=[common]).add_argument("paths", nargs="+")
    gen = sub.add_parser("generated", parents=[common])
    gen.add_argument("--write", action="store_true", help="rewrite the blocks that differ from their source")
    gen.add_argument("--block", action="append", metavar="TARGET=SOURCE",
                     help="a generated block, instead of the config's generated_blocks (repeatable)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        root = git_root(Path.cwd())
        repo = Repo(root, load_config(root, args.config), args.base)
        commands = {
            "tags": lambda: cmd_tags(repo),
            "paths": lambda: cmd_paths(repo),
            "claude-md": lambda: cmd_claude_md(repo),
            "routes": lambda: cmd_routes(repo),
            "rule-ids": lambda: cmd_rule_ids(repo),
            "rules-read": lambda: cmd_rules_read(repo),
            "numbers": lambda: cmd_numbers(repo),
            "scope": lambda: cmd_scope(repo),
            "gated": lambda: cmd_gated(repo, args.log),
            "exceptions": lambda: cmd_exceptions(repo),
            "report": lambda: cmd_report(repo, args.range),
            "rules-for": lambda: cmd_rules_for(repo, args.paths),
            "generated": lambda: cmd_generated(repo, args.block, args.write),
        }
        return commands[args.cmd]()
    except ConfigError as exc:
        print(f"docs_check.py: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
