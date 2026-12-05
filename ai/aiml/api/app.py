import os

# Disable Gradio's SSR Node proxy so it does not claim port 7860 before Uvicorn binds it
os.environ["GRADIO_SSR_MODE"] = "false"

try:
    import spaces
except ImportError:
    spaces = None

import gradio as gr
import uvicorn

from main import app as fastapi_app, model as sbert_model


def _test_embed(text: str):
    vec = sbert_model.encode(text or "SkillSwap mentorship").tolist()
    return f"OK — {len(vec)} dimensions"


if spaces is not None:
    _test_embed = spaces.GPU(_test_embed)

with gr.Blocks(title="SkillSwap AI Matching Service") as status_ui:
    gr.Markdown(
        "# SkillSwap AI Matching Service\n"
        "SBERT (`all-MiniLM-L6-v2`) + `pgvector` recommendation microservice is running.\n\n"
        "- `GET /` — Health check\n"
        "- `GET /test-supabase` — Validate Supabase connection\n"
        "- `POST /embed` — Generate and store 384-d profile embedding\n"
        "- `GET /recommendations/{student_id}` — Top 3 reranked mentors"
    )
    sample_in = gr.Textbox(label="Test text", value="Python and Machine Learning mentor")
    sample_out = gr.Textbox(label="Embedding status")
    gr.Button("Test Model").click(_test_embed, inputs=sample_in, outputs=sample_out)

# Mount Gradio UI on /ui so FastAPI endpoints remain at /, /embed, /recommendations/{student_id}
app = gr.mount_gradio_app(fastapi_app, status_ui, path="/ui")

if __name__ == "__main__":
    port = int(os.getenv("GRADIO_SERVER_PORT") or os.getenv("PORT") or "7860")
    uvicorn.run(app, host="0.0.0.0", port=port)
