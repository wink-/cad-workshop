"""Session-only benchmark desk. Accept data, never client-side filesystem paths."""

from ..parts.catalog import require
from . import report, results, suite


class Desk:
    def __init__(self):
        self.runs = {}

    def add(self, run):
        require(
            len(self.runs) < 24 or run["sha256"] in self.runs,
            "Export your reports, then clear the session.",
        )
        self.runs[run["sha256"]] = run
        return run

    def handle(self, q):
        action = q["action"]
        if action == "catalog":
            return {
                "tasks": {
                    k: {"title": v[0], "prompt": v[2]} for k, v in suite.TASKS.items()
                },
                "suite": suite.VERSION,
                "rubric": results.RUBRIC,
                "weights": results.WEIGHTS,
                "runs": [
                    {
                        "id": k,
                        **{
                            name: r["entry"][name]
                            for name in ("agent", "model", "skill", "trial")
                        },
                    }
                    for k, r in self.runs.items()
                ],
            }
        if action == "pack":
            return suite.pack()
        if action == "clear":
            self.runs.clear()
            return {}
        if action == "reference":
            return self.add(results.evaluate())
        if action == "load":
            require(isinstance(q["text"], str), "Select a JSON file.")
            data = results.decode(q["text"].encode(), results.REPORT_LIMIT)
            if "schema" in data:
                results.verify(data)
                return self.add(data)
            return self.add(results.evaluate(data))
        if action in ("compare", "comparison-html"):
            require(q["baseline"] in self.runs, "Choose a baseline.")
            order = [self.runs[q["baseline"]]] + [
                r for k, r in self.runs.items() if k != q["baseline"]
            ]
            diff = results.compare(order)
            return (
                report.comparison(diff).encode()
                if action == "comparison-html"
                else diff
            )
        require(q["id"] in self.runs, "This run is no longer in memory.")
        run = self.runs[q["id"]]
        if action == "json":
            # Preserve numeric tokens (70.0 vs 70) for the digest on a browser round trip.
            return suite.canonical(run)
        if action == "show":
            return run
        if action == "review":
            return self.add(results.review(run, q["ratings"]))
        if action == "feedback":
            from . import feedback

            require(not run["reference"], "Choose a participant submission.")
            return feedback.request(
                run["entry"], {k: v.decode() for k, v in suite.contents().items()}
            )
        if action == "verify":
            return results.replay(run)
        if action in ("html", "blind"):
            return report.card(run, action == "blind").encode()
        raise ValueError("Unknown benchmark action.")
