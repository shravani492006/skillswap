import os
import gradio as gr
import uvicorn

from main import app as fastapi_app

with gr.Blocks(title="SkillSwap AI Matching Service") as status_ui:
    gr.Markdown(
        "# SkillSwap AI Matching Service\n"
        "SBERT (`all-MiniLM-L6-v2`) + `pgvector` recommendation microservice is running.\n\n"
        "- `GET /` — Health check\n"
        "- `GET /test-supabase` — Validate Supabase connection\n"
        "- `POST /embed` — Generate and store 384-d profile embedding\n"
        "- `GET /recommendations/{student_id}` — Top 3 reranked mentors"
    )

# Mount Gradio UI on /ui so FastAPI endpoints remain at /, /embed, /recommendations/{student_id}
app = gr.mount_gradio_app(fastapi_app, status_ui, path="/ui")

if __name__ == "__main__":
    port = int(os.getenv("PORT", "7860"))
    uvicorn.run(app, host="0.0.0.0", port=port)
