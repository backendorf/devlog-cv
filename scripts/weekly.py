"""Ciclo semanal: coleta a semana e abre (ou atualiza) a issue de autoavaliação.

Uso:
  python scripts/weekly.py [--week 2026-W50] [--dry-run]

Sem --week, usa a semana ISO anterior. Não grava arquivos no repositório: a issue é o registro
da semana, e o relatório mensal faz a própria coleta do mês.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import selfreview  # noqa: E402
import worklog  # noqa: E402

STALE_MONTHS = 6
MIN_RELEVANCE_ALERT = 3


def last_change(root: Path, *paths: str) -> dt.date | None:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", *paths], cwd=root,
                             capture_output=True, text=True, check=True).stdout.strip()
        return dt.date.fromisoformat(out) if out else None
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError):
        return None


def staleness_warnings(root: Path, today: dt.date) -> list[str]:
    """Defasagem do CV (docs/automacao.md)."""
    warnings = []
    changed = last_change(root, "cv.json")
    if changed is None:
        return warnings
    if (today - changed).days > STALE_MONTHS * 30:
        warnings.append(f"O CV (cv.json) não muda desde {changed.isoformat()}.")
    timeline = json.loads((root / "timeline.json").read_text(encoding="utf-8"))
    newer = [e for e in timeline.get("events", timeline) if isinstance(e, dict)
             and e.get("type") in ("certificate", "course", "event")
             and e.get("relevance", 0) >= MIN_RELEVANCE_ALERT
             and e.get("date", "") > changed.isoformat()]
    if newer:
        warnings.append(f"{len(newer)} certificado(s) de relevância alta posteriores à última revisão do CV.")
    return warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--week", help="semana ISO, ex.: 2026-W50")
    parser.add_argument("--dry-run", action="store_true", help="mostra a issue no log, sem criar nada")
    args = parser.parse_args(argv)

    root = worklog.ROOT
    today = dt.date.today()
    week = args.week or worklog.previous_week(today)
    period = worklog.week_period(week)

    config = worklog.load_config(root)
    if config is None:
        print("Nenhum secret GH_TOKEN_* (nem private/sources.json): sem dados da semana, nenhuma issue aberta.")
        return 0
    if reason := worklog.refuse_public_repo():
        print(f"::error::Coleta recusada: {reason}")
        return 1
    warnings = staleness_warnings(root, today)
    allowlist, sources = config
    col = worklog.collect(period, allowlist, sources)
    for name, exp in worklog.expiring_tokens(col.sources, today):
        warnings.append(f"Token da fonte {name} expira em {exp}.")

    goals = selfreview.load_goals(root)
    repo = None if args.dry_run else selfreview.Repo()
    # Compromisso da semana anterior, literal, para a pergunta "Fiz o que quis mudar?".
    previous = selfreview.week_answers(repo, worklog.previous_week(period.start)).get("mudar") if repo else None
    body = selfreview.issue_body(week, period.start.isoformat(), period.end.isoformat(), col, warnings,
                                 previous=previous, goals=goals)
    title = selfreview.title_for(week)
    if args.dry_run:
        # O log do Actions é visível a quem tem acesso ao repo (privado). Mesmo assim, no dry-run
        # mostramos só o resumo, sem títulos de PR.
        n_d = len(col.deliveries)
        n_r = len(col.reviews)
        print(f"[dry-run] {title}: {n_d} entrega(s), {n_r} revisão(ões), {len(warnings)} aviso(s).")
        return 0
    action, number = repo.upsert_issue(title, body)
    print(f"Issue #{number} {action}: {title}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
