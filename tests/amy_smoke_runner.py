"""Opt-in smoke helper. Not a product mode or API entry point."""
import os
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

if __name__ == "__main__":
    assert os.environ.get("RUN_AMY_SMOKE") == "1"
    assert os.environ.get("PYTHON_DOTENV_DISABLED") == "1"
    import faceless_local as pipeline
    import tool_runner

    def script(topic, beats, log=print):
        return pipeline._Script(title="Private Amy test", hook="A voice test",
            beats=[pipeline._Beat(narration=text, visual_query="private colour test") for text in (
                "This is Amy, speaking in a private studio test.",
                "Each scene follows the voice with a clear caption.",
                "This preview does not establish commercial rights.")])

    pipeline.write_script = script
    # Keep the test light; production retains its existing 1080x1920 output.
    pipeline.W, pipeline.H = 360, 640
    tool_runner.run(os.path.abspath(sys.argv[1]))
