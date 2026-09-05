"""Private worker child for long-running Faceless and Ranking pipelines.

No web routes or database writes. The parent owns leases, cancellation,
validation, credit settlement and promotion into owner-scoped storage.
"""
import json
import os
import sys
from types import SimpleNamespace


def run(workdir: str) -> None:
    import voice_config
    voice_config.assert_startup_safe()
    with open(os.path.join(workdir, "tool-input.json"), encoding="utf-8") as handle:
        payload = json.load(handle)
    if payload["kind"] == "faceless":
        import faceless_service as service
    elif payload["kind"] == "ranking":
        import ranking_service as service
    else:
        raise ValueError("unsupported tool")

    def stage(value):
        temporary = os.path.join(workdir, "tool-stage.tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(value)
        os.replace(temporary, os.path.join(workdir, "tool-stage.txt"))

    result = service.run(None, SimpleNamespace(params=payload["params"]),
                         workdir, on_stage=stage)
    with open(os.path.join(workdir, "tool-result.json"), "w", encoding="utf-8") as handle:
        json.dump(result, handle)


if __name__ == "__main__":
    run(os.path.abspath(sys.argv[1]))
