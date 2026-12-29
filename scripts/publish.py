#!/usr/bin/env python3
"""Refaz a parte pública (monthly/) a partir dos relatórios privados que já existem e da allowlist atual.

Não chama o GitHub nem a IA, não altera private/reports. Rodar depois de mudar private/allowlist.json:
projeto liberado passa a aparecer na timeline; projeto retirado (ou publish: false) sai dela.

Com GOOGLE_API_KEY e um intervalo --de/--ate, escreve o texto público de cada projeto desses meses
(scripts/month_summary.py) a partir das frentes já guardadas; o texto existente é mantido enquanto o
projeto continuar no mês. Sem intervalo, não chama a IA.
"Skills novas" são recalculadas em ordem cronológica sobre todos os relatórios (um retroativo
acrescenta meses anteriores); o primeiro mês com skills fica sem "novas".

Uso: python scripts/publish.py [--root .] [--de AAAA-MM --ate AAAA-MM] [--resumir] [--sem-resumo]
(a IA só escreve com --de/--ate, no máximo 4 meses por execução; sem eles, nenhuma chamada à IA)
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import month_summary
import worklog

MONTH_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"


def publish(root: Path, blurb: worklog.Blurb | None = None, force: bool = False,
            months_only: set[str] | None = None) -> list[str]:
    """Regrava monthly/ inteiro. Devolve os meses publicados.

    Com `months_only`, a IA só é chamada para esses meses; os demais têm projetos e skills
    atualizados, mas mantêm os textos que já têm."""
    allowlist_path = root / "private/allowlist.json"
    allowlist = json.loads(allowlist_path.read_text(encoding="utf-8")) if allowlist_path.exists() else {}
    reports = sorted((root / "private/reports").glob(MONTH_GLOB))
    if not reports:  # cópia nova, ainda sem coleta: mantém os meses de exemplo
        return sorted(p.stem for p in (root / "monthly").glob(MONTH_GLOB))
    months = {p.stem for p in reports}
    for stale in (root / "monthly").glob(MONTH_GLOB):
        if stale.stem not in months:  # mês público sem relatório privado: não há de onde vir
            stale.unlink()
    loaded = [json.loads(path.read_text(encoding="utf-8")) for path in reports]
    new_skills = worklog.chronological_new_skills(loaded)
    for report in loaded:  # só na cópia em memória: private/reports não muda
        inside = months_only is None or report["month"] in months_only
        worklog.write_public(root, {**report, "new_skills": new_skills[report["month"]]}, allowlist,
                             blurb if inside else None, force and inside)
    return json.loads((root / "monthly/index.json").read_text(encoding="utf-8"))["months"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=worklog.ROOT)
    parser.add_argument("--resumir", action="store_true", help="refazer os resumos já existentes")
    parser.add_argument("--sem-resumo", action="store_true", help="não chamar a IA")
    parser.add_argument("--de", help="primeiro mês (AAAA-MM) em que a IA escreve; com --ate")
    parser.add_argument("--ate", help="último mês (AAAA-MM) em que a IA escreve; com --de")
    args = parser.parse_args()
    only = None
    if args.de or args.ate:
        if not (args.de and args.ate):
            parser.error("--de e --ate vão juntos")
        only = set(worklog.months_between(args.de, args.ate))
        if len(only) > worklog.MAX_RANGE_MONTHS:
            parser.error(f"intervalo de {len(only)} meses; o máximo é {worklog.MAX_RANGE_MONTHS} por execução")
    elif args.resumir:
        parser.error(f"--resumir exige --de e --ate (no máximo {worklog.MAX_RANGE_MONTHS} meses)")
    # A IA só escreve quando o autor pede um intervalo; sem ele (execução automática), só projetos e skills.
    blurb = None if args.sem_resumo or only is None else month_summary.Summarizer(log=lambda m: print(m, flush=True))
    months = publish(args.root, blurb, args.resumir, only)
    print(f"Meses públicos: {', '.join(months) or 'nenhum'}")
    for m in months:
        data = json.loads((args.root / "monthly" / f"{m}.json").read_text(encoding="utf-8"))
        texts = data.get("project_summaries") or {}
        print(f"{m}: {len(texts)} de {len(data['projects'])} projeto(s) com texto")


if __name__ == "__main__":
    main()
