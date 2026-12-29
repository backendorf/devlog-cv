"""Relatório mensal e coleta retroativa (docs/automacao.md).

Uso:
  python scripts/monthly.py [--month 2026-11] [--dry-run] [--force]
  python scripts/monthly.py --from 2026-01 --to 2026-06 --backfill [--dry-run] [--force]

Sem --month, usa o mês anterior. Grava:
  private/reports/AAAA-MM.json e .md   (completo, privado)
  private/reviews/AAAA-Www.md          (respostas copiadas literalmente das issues; não no backfill)
  monthly/AAAA-MM.json e index.json    (público, mínimo; só projetos da allowlist com publish: true)

Resumo e skills por projeto: Gemini (scripts/ai_summary.py), se houver GOOGLE_API_KEY.
Fontes: os secrets GH_TOKEN_* (login e validade lidos da API) ou private/sources.json.
Coleta tudo o que cada token alcança; a allowlist (opcional) só nomeia e libera para o site.

Mês já pronto (relatório completo, IA ok, versão atual da coleta) é pulado; --force refaz.
Reexecutar um mês refeito sobrescreve os arquivos daquele mês. O workflow abre o PR.
Modelo do Gemini que caiu (cota diária, tentativas esgotadas) não é tentado de novo nos meses seguintes.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_summary  # noqa: E402
import month_summary  # noqa: E402
import selfreview  # noqa: E402
import worklog  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--month")
    parser.add_argument("--from", dest="first")
    parser.add_argument("--to", dest="last")
    parser.add_argument("--backfill", action="store_true", help="sem campos humanos e sem autoavaliações")
    parser.add_argument("--dry-run", action="store_true", help="não grava; mostra o relatório no log")
    parser.add_argument("--force", action="store_true", help="refaz meses já prontos")
    args = parser.parse_args(argv)

    import datetime as dt
    root = worklog.ROOT
    if args.first or args.last:
        if not (args.first and args.last):
            parser.error("--from e --to vão juntos")
        months = worklog.months_between(args.first, args.last)
        if len(months) > worklog.MAX_RANGE_MONTHS:
            parser.error(f"intervalo de {len(months)} meses; o máximo é {worklog.MAX_RANGE_MONTHS} por execução")
    else:
        months = [args.month or worklog.previous_month(dt.date.today())]
    current = f"{dt.date.today():%Y-%m}"
    open_months = [m for m in months if m >= current]
    months = [m for m in months if m < current]
    if open_months:
        # Mês em andamento geraria relatório parcial; ignora com aviso em vez de falhar.
        print(f"Ignorados (mês atual ou futuro, ainda não encerrado): {', '.join(open_months)}.")
    if not months:
        parser.error(f"nenhum mês encerrado no intervalo; o último mês encerrado é "
                     f"{worklog.previous_month(dt.date.today())}")

    config = worklog.load_config(root)
    if config is None:
        print("Nenhum secret GH_TOKEN_* (nem private/sources.json): nada a coletar.")
        return 0
    if reason := worklog.refuse_public_repo():
        print(f"::error::Coleta recusada: {reason}")
        return 1
    allowlist, sources = config

    repo = None
    if not args.backfill and os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPOSITORY"):
        repo = selfreview.Repo()

    if not args.force:
        done = [m for m in months if worklog.is_done(root / "private/reports", m, args.backfill)]
        if done:
            print(f"Já prontos, pulados (use --force para refazer): {', '.join(done)}.")
        months = [m for m in months if m not in done]
        if not months:
            print("Nada a fazer.")
            return 0

    down: set[str] = set()  # modelos do Gemini fora do ar nesta execução
    blurb = month_summary.Summarizer(log=lambda m: print(m, flush=True))  # resumo público, um por mês
    # Do mais antigo para o mais novo: skills novas dependem dos meses anteriores.
    for month in months:
        col = worklog.collect(worklog.month_period(month), allowlist, sources)
        answers = None
        if repo is not None:
            weeks = worklog.weeks_of_month(month)
            after = worklog.previous_week(worklog.week_period(weeks[-1]).start + dt.timedelta(days=14))
            answers = selfreview.collect_answers(repo, weeks, root / "private/reviews", write=not args.dry_run,
                                                 goals=selfreview.load_goals(root), next_week=after)
        ai = ai_summary.summarize(col, down=down)
        report = worklog.build_report(col, allowlist, root / "private/reports", args.backfill, answers, ai=ai)
        status = "completo" if report["complete"] else "INCOMPLETO"
        public = worklog.public_summary(report, allowlist)
        ai_status = report["ai"].get("status") + (f" ({report['ai']['error']})" if report["ai"].get("error") else "")
        print(f"{month}: {report['counts']['prs']} PR(s), {report['counts']['reviews']} revisão(ões), "
              f"{report['counts']['commits']} commit(s), {len(report['projects'])} projeto(s), "
              f"{len(report['skills'])} skill(s), IA: {ai_status}, público: {'sim' if public else 'não'}, {status}.")
        if args.dry_run:
            # Mesmo conteúdo do relatório privado (sem títulos, links ou mensagens): o log do
            # Actions é privado neste repo. Serve para conferir as frentes antes de gravar.
            print(worklog.report_markdown(report))
        else:
            worklog.write_outputs(root, report, allowlist, blurb)
    return 0


if __name__ == "__main__":
    sys.exit(main())
