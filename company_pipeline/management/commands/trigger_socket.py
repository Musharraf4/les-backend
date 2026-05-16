from django.core.management.base import BaseCommand, CommandError

from company_pipeline.models import PipelineItem, StageTemplate


class Command(BaseCommand):
    """
    Usage:

      # Take any item in email_outreach and move it to its next stage
      # (as defined by StageTemplate.next_code) and trigger websocket
      python manage.py trigger_socket email_outreach

      # Restrict to a specific pipeline
      python manage.py trigger_socket email_outreach --pipeline-id=PIPELINE_UUID

      # Process ALL items in that stage (not just one)
      python manage.py trigger_socket email_outreach --pipeline-id=PIPELINE_UUID --all
    """
    help = (
        "Take a stage TEMPLATE code, grab PipelineItem(s) currently in that stage, "
        "move them to the NEXT stage defined by StageTemplate.next_code, "
        "and trigger the websocket via PipelineItem.transition_to_codes()."
    )

    def add_arguments(self, parser):
        # 🔹 Positional argument: the FROM stage code
        parser.add_argument(
            "from_stage",                     # <-- this is the key name in options
            type=str,
            help="StageTemplate.code to move FROM (e.g. email_outreach)",
        )

        parser.add_argument(
            "--pipeline-id",
            type=str,
            help="Optional Pipeline UUID to limit items to a specific pipeline.",
        )

        parser.add_argument(
            "--all",
            action="store_true",
            help="If set, process ALL items in this stage instead of just one.",
        )

    def handle(self, *args, **options):
        # 🔹 match the name used in add_arguments()
        from_stage_code = options["from_stage"]
        pipeline_id = options.get("pipeline_id")
        process_all = options["all"]

        # 1) Get StageTemplate for the FROM stage
        try:
            from_tpl = StageTemplate.objects.get(code=from_stage_code)
        except StageTemplate.DoesNotExist:
            raise CommandError(f"StageTemplate with code='{from_stage_code}' not found.")

        # 2) Resolve NEXT StageTemplate via next_code
        next_tpl = from_tpl.get_next_template()
        if not next_tpl:
            raise CommandError(
                f"StageTemplate '{from_stage_code}' has no next_code configured, "
                f"or the target StageTemplate does not exist."
            )

        # 3) Get PipelineItem(s) currently in this stage
        items_qs = PipelineItem.objects.filter(current_stage__template=from_tpl)

        if pipeline_id:
            items_qs = items_qs.filter(pipeline_id=pipeline_id)

        if not items_qs.exists():
            raise CommandError(
                f"No PipelineItem found in stage '{from_stage_code}'"
                + (f" for pipeline {pipeline_id}" if pipeline_id else "")
            )

        if not process_all:
            items_qs = items_qs[:1]  # just take "any" one item

        count = 0
        for item in items_qs:
            prev_code = from_stage_code
            next_code = next_tpl.code

            # 4) Use your model helper (this will also trigger websocket via on_commit)
            item.transition_to_codes(
                to_stage_code=next_code,
                note=f"CLI transition → '{prev_code}' → '{next_code}'",
            )

            self.stdout.write(
                self.style.SUCCESS(
                    f"Item {item.id} moved from '{prev_code}' → '{next_code}' "
                    f"(pipeline={item.pipeline_id}) and websocket triggered."
                )
            )
            count += 1

        self.stdout.write(self.style.SUCCESS(f"Done. Processed {count} item(s)."))
