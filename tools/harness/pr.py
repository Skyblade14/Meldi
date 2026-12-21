#!/usr/bin/env python3
"""PR-Schritt der Harness: Branch pushen, PR anlegen, CI verfolgen und Fehler an den fixer geben.

Nie Labels setzen, nie mergen, kein Auto-Merge. Der Merge bleibt beim Nutzer.
"""

import json
import os
import re
import subprocess
import time
from pathlib import Path, PurePosixPath

try:
    from . import ablauf, gates, opencode
    from .plan import Plan, lade_plan
except ImportError:  # direkt als Skript oder über harness.py gestartet
    import ablauf
    import gates
    import opencode
    from plan import Plan, lade_plan

ROOT = Path(__file__).resolve().parents[2]
GH_ENV = "MELDI_HARNESS_GH"
MAX_CI_RUNDEN = 3
MAX_LOG_ZEILEN = 150
STANDARD_TIMEOUT_S = 1200


def _timeout() -> int:
    roh = os.environ.get("MELDI_HARNESS_TIMEOUT", str(STANDARD_TIMEOUT_S))
    try:
        return max(1, int(roh))
    except ValueError:
        return STANDARD_TIMEOUT_S


def _git(ordner: Path, *argumente: str, check: bool = True) -> subprocess.CompletedProcess:
    ergebnis = subprocess.run(
        ["git", "-C", str(ordner), *argumente],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and ergebnis.returncode != 0:
        text = (ergebnis.stderr or ergebnis.stdout or "").strip()
        raise ValueError(f"git {' '.join(argumente)} fehlgeschlagen: {text}")
    return ergebnis


def _ausgabe(ergebnis: subprocess.CompletedProcess) -> str:
    return "\n".join(t for t in (ergebnis.stdout, ergebnis.stderr) if t)


def _gh(worktree: Path, argumente: list[str]) -> subprocess.CompletedProcess:
    programm = os.environ.get(GH_ENV, "gh")
    befehl = [programm, *argumente]
    if os.name == "nt" and programm.lower().endswith((".cmd", ".bat")):
        befehl = [os.environ.get("COMSPEC", "cmd.exe"), "/c", programm, *argumente]
    return subprocess.run(
        befehl,
        cwd=worktree,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _arbeitsbaum(root: Path, branch: str) -> Path:
    gefunden = ablauf._worktree_mit_branch(root, branch)
    return gefunden if gefunden is not None else root


def _basis_ref(worktree: Path) -> str:
    for ref in ("origin/main", "main"):
        ergebnis = _git(worktree, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        if ergebnis.returncode == 0:
            return ref
    raise ValueError("Basis-Ref main nicht gefunden")


def _plan_titel(text: str, slug: str) -> str:
    for zeile in text.splitlines():
        treffer = re.match(r"^#\s+Plan:\s*(.+?)\s*$", zeile)
        if treffer:
            return treffer.group(1)
    return slug


def _abschnitt(text: str, ueberschrift: str) -> str:
    zeilen = text.splitlines()
    gesucht = f"## {ueberschrift}"
    start = None
    for i, zeile in enumerate(zeilen):
        if zeile.strip().lower() == gesucht.lower():
            start = i
            break
    if start is None:
        return ""
    inhalt: list[str] = []
    for zeile in zeilen[start + 1 :]:
        if zeile.startswith("## "):
            break
        inhalt.append(zeile)
    return "\n".join(inhalt).strip()


def _neue_katalog_eintraege(worktree: Path, basis: str) -> list[str]:
    diff = _git(worktree, "diff", f"{basis}...HEAD", "--", "docs/funktionen.md", check=False).stdout
    eintraege: list[str] = []
    for zeile in diff.splitlines():
        if zeile.startswith("+++"):
            continue
        if zeile.startswith("+"):
            inhalt = zeile[1:].strip()
            if inhalt and inhalt not in eintraege:
                eintraege.append(inhalt)
    return eintraege


def _geaenderte_dateien(worktree: Path, basis: str) -> list[str]:
    ausgabe = _git(worktree, "diff", "--name-only", f"{basis}...HEAD").stdout
    return [zeile.strip() for zeile in ausgabe.splitlines() if zeile.strip()]


def _testinfrastruktur(worktree: Path, basis: str, dateien: list[str]) -> list[str]:
    treffer: list[str] = []
    for pfad in dateien:
        norm = pfad.replace("\\", "/")
        name = PurePosixPath(norm).name
        diff = _git(worktree, "diff", f"{basis}...HEAD", "--", norm, check=False).stdout
        diff_klein = diff.lower()
        notizen: list[str] = []
        if name == "conftest.py":
            notizen.append("conftest.py")
        if "waechter" in diff_klein or "wächter" in diff_klein or "waechter" in norm.lower():
            if "waechter" not in notizen:
                notizen.append("waechter")
        if "addopts" in diff:
            notizen.append("addopts")
        if name.startswith(("vite.config.", "vitest.config.")) or "vitest" in diff_klein:
            notizen.append("Vitest-Konfiguration")
        if notizen:
            treffer.append(f"- `{norm}` ({', '.join(notizen)})")
    return treffer


def _build_body(
    plan: Plan,
    plan_text: str,
    plan_rel: str,
    katalog_eintraege: list[str],
    testinfra: list[str],
) -> str:
    teile: list[str] = []
    teile.append("## Ziel")
    teile.append(_abschnitt(plan_text, "Ziel") or "(nicht im Plan angegeben)")
    teile.append("")
    teile.append("## Steps")
    for step in sorted(plan.steps, key=lambda s: (s.welle or 0, s.id or "")):
        teile.append(f"- `{step.id}` (Welle {step.welle}): {step.titel or ''}".rstrip())
    teile.append("")
    teile.append("## Neue Einträge in docs/funktionen.md")
    if katalog_eintraege:
        teile.extend(f"- {eintrag}" for eintrag in katalog_eintraege)
    else:
        teile.append("- keine")
    teile.append("")
    teile.append("## Geänderte Testinfrastruktur")
    if testinfra:
        teile.extend(testinfra)
    else:
        teile.append("- keine")
    teile.append("")
    teile.append("## Plan")
    teile.append(f"- `{plan_rel}`")
    teile.append("")
    teile.append("---")
    teile.append("🤖 Erstellt mit der Meldi-Harness.")
    teile.append("")
    return "\n".join(teile)


def _log_auszug(text: str) -> str:
    return "\n".join(text.splitlines()[-MAX_LOG_ZEILEN:])


def _checks_json(worktree: Path) -> list[dict]:
    ergebnis = _gh(worktree, ["pr", "checks", "--json", "name,state,link"])
    try:
        daten = json.loads(ergebnis.stdout)
    except (TypeError, ValueError):
        return []
    if not isinstance(daten, list):
        return []
    return [eintrag for eintrag in daten if isinstance(eintrag, dict)]


def _warte_auf_checks(worktree: Path) -> list[dict]:
    ende = time.monotonic() + min(_timeout(), 300)
    while True:
        checks = _checks_json(worktree)
        if checks:
            return checks
        if time.monotonic() >= ende:
            return []
        time.sleep(2)


def _run_id(worktree: Path, branch: str, checks: list[dict]) -> str | None:
    def zuerst_fehlerhaft(eintrag: dict) -> bool:
        zustand = str(eintrag.get("state", "")).upper()
        return zustand not in {"FAILURE", "ERROR", "TIMED_OUT", "CANCELLED"}

    for check in sorted(checks, key=zuerst_fehlerhaft):
        treffer = re.search(r"/runs/(\d+)", str(check.get("link") or ""))
        if treffer:
            return treffer.group(1)
    ergebnis = _gh(
        worktree, ["run", "list", "--branch", branch, "--limit", "5", "--json", "databaseId,conclusion"]
    )
    try:
        laeufe = json.loads(ergebnis.stdout)
    except (TypeError, ValueError):
        return None
    if not isinstance(laeufe, list):
        return None
    for lauf in laeufe:
        if (
            isinstance(lauf, dict)
            and lauf.get("databaseId") is not None
            and str(lauf.get("conclusion", "")).lower() in {"failure", "timed_out", "cancelled"}
        ):
            return str(lauf["databaseId"])
    for lauf in laeufe:
        if isinstance(lauf, dict) and lauf.get("databaseId") is not None:
            return str(lauf["databaseId"])
    return None


def _ci_log(worktree: Path, branch: str, checks: list[dict]) -> str:
    run_id = _run_id(worktree, branch, checks)
    if not run_id:
        return ""
    log = _gh(worktree, ["run", "view", run_id, "--log-failed"])
    return _log_auszug(_ausgabe(log))


def _fixer_auftrag(plan: Plan, plan_rel: str, auszug: str, runde: int) -> str:
    return "\n".join(
        [
            f"# CI-Fehler beheben ({plan.slug}, Runde {runde})",
            "",
            f"Die CI-Prüfungen für den PR des Plans {plan_rel} sind rot.",
            "Behebe die Ursache mit dem kleinsten sinnvollen Diff.",
            "Ändere keine Tests und schwäche sie nie ab. Keine Commits, kein Push, keine Labels, kein Merge.",
            "",
            "## Log-Auszug des fehlgeschlagenen Jobs (letzte 150 Zeilen)",
            "```",
            auszug,
            "```",
            "",
        ]
    )


def _pruefungen(worktree: Path, basis: str) -> list[gates.Pruefung]:
    geaendert = gates.geaendert(worktree, basis)
    stufe = gates.stufe_fuer("voll", geaendert)
    return [
        gates.testschutz(worktree, basis),
        gates.leak(worktree, geaendert),
        gates.regression(worktree, stufe),
    ]


def _commit_und_push(worktree: Path, branch: str, runde: int) -> None:
    _git(worktree, "add", "-A")
    if _git(worktree, "status", "--porcelain").stdout.strip():
        _git(worktree, "commit", "-m", f"harness: CI-Fehler beheben (Runde {runde})")
    _git(worktree, "push", "-u", "origin", branch)


def _eskaliere(root: Path, plan: Plan, branch: str, ausloeser: str, auszug: str) -> int:
    zustand = ablauf._lade_zustand_optional(root, plan.slug)
    if not zustand:
        zustand = {"slug": plan.slug, "branch": branch, "steps": {}, "wellen": {}, "hinweise": {}}
    lauf = ablauf.Lauf(plan.slug, plan, root, branch, zustand)
    rc = ablauf.eskaliere(lauf, ausloeser, None, auszug)
    # Für den PR-Schritt gibt es keinen Step, der mit einem Hinweis weiterlaufen könnte.
    return rc if rc != 0 else 10


def fuehre_pr_aus(plan_pfad: Path, root: Path | None = None) -> int:
    root = Path(root).resolve() if root is not None else ROOT
    plan_pfad = Path(plan_pfad)
    plan = lade_plan(plan_pfad)
    plan_text = plan_pfad.read_text(encoding="utf-8")

    zustand = ablauf._lade_zustand_optional(root, plan.slug)
    branch = str(zustand.get("branch") or f"harness/{plan.slug}")
    worktree = _arbeitsbaum(root, branch)
    basis = _basis_ref(worktree)

    try:
        plan_rel = plan_pfad.resolve().relative_to(root).as_posix()
    except ValueError:
        plan_rel = plan_pfad.as_posix()

    _git(worktree, "push", "-u", "origin", branch)

    titel = _plan_titel(plan_text, plan.slug)
    geaendert = _geaenderte_dateien(worktree, basis)
    katalog_eintraege = _neue_katalog_eintraege(worktree, basis)
    testinfra = _testinfrastruktur(worktree, basis, geaendert)
    body = _build_body(plan, plan_text, plan_rel, katalog_eintraege, testinfra)
    # Als Datei, nicht als Argument: Unter Windows läuft gh über cmd.exe, das Argumente am
    # ersten Zeilenumbruch abschneidet.
    body_datei = root / ".harness" / plan.slug / "pr-body.md"
    body_datei.parent.mkdir(parents=True, exist_ok=True)
    body_datei.write_text(body, encoding="utf-8")

    ergebnis = _gh(
        worktree,
        [
            "pr",
            "create",
            "--base",
            "main",
            "--head",
            branch,
            "--title",
            titel,
            "--body-file",
            str(body_datei),
        ],
    )
    if ergebnis.returncode != 0:
        raise ValueError(f"gh pr create fehlgeschlagen: {_ausgabe(ergebnis).strip()}")
    print(_ausgabe(ergebnis).strip())

    letzter_auszug = ""
    for runde in range(1, MAX_CI_RUNDEN + 1):
        if _gh(worktree, ["pr", "checks", "--watch"]).returncode == 0:
            return 0
        checks = _warte_auf_checks(worktree)
        if not letzter_auszug:
            letzter_auszug = _ci_log(worktree, branch, checks) or "Die CI ist rot (kein Log erhalten)."

        auftrag = _fixer_auftrag(plan, plan_rel, letzter_auszug, runde)
        log_pfad = root / ".harness" / plan.slug / "logs" / f"ci-fixer-{runde}.log"
        agent_ergebnis = opencode.rufe_auf(
            "fixer",
            auftrag,
            worktree,
            opencode.STANDARD_MODELL,
            _timeout(),
            log_pfad,
        )
        if not agent_ergebnis.ok:
            auszug = agent_ergebnis.text or ("Timeout" if agent_ergebnis.timeout else "Agent ohne Ausgabe")
            ausloeser = "Agent-Timeout" if agent_ergebnis.timeout else "Agent-Fehler (Fixer)"
            return _eskaliere(root, plan, branch, ausloeser, auszug)

        pruefungen = _pruefungen(worktree, basis)
        fehlgeschlagen = [p for p in pruefungen if not p.ok]
        if fehlgeschlagen:
            letzter_auszug = "\n\n".join(
                f"{p.name}:\n{p.auszug}".strip() if p.auszug else p.name for p in fehlgeschlagen
            )
            continue

        _commit_und_push(worktree, branch, runde)
        letzter_auszug = ""

    if _gh(worktree, ["pr", "checks", "--watch"]).returncode == 0:
        return 0
    checks = _warte_auf_checks(worktree)
    auszug = _ci_log(worktree, branch, checks) or "Die CI blieb nach drei Runden rot."
    return _eskaliere(root, plan, branch, "CI nach drei Runden rot", auszug)


def _befehl_pr(args) -> int:
    return fuehre_pr_aus(args.plan_pfad)


def einrichten(parser) -> None:
    parser.add_argument("plan_pfad", type=Path, help="Pfad der Plan-Markdown-Datei")
    parser.set_defaults(func=_befehl_pr)


BEFEHL = ("pr", einrichten)
