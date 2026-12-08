"""OpenRouter call for the Compilation Engine test run."""

import json
import os

from dotenv import find_dotenv, load_dotenv

from app.intelligence_desk.compilation.schemas import CompilationOutput


MODEL_NAME = "nvidia/nemotron-3-ultra-550b-a55b:free"
load_dotenv(find_dotenv(usecwd=True))


def generate_compilation(prompt: str) -> tuple[str, str]:
    """Return the raw JSON response and model name from OpenRouter."""
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        raise ValueError("OPENROUTER_API_KEY is required for the Compilation Engine test.")

    from openai import OpenAI

    client = OpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        default_headers={
            "HTTP-Referer": "https://github.com/GoLu-Jii/RAVN",
            "X-Title": "RAVN Compilation Engine",
        },
    )
    schema = json.dumps(CompilationOutput.model_json_schema(), ensure_ascii=False)
    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[{
            "role": "user",
            "content": (
                f"{prompt}\n\nReturn only one JSON object matching this schema:\n{schema}"
            ),
        }],
        temperature=0.1,
        max_tokens=8192,
    )
    raw_output = response.choices[0].message.content
    if not isinstance(raw_output, str) or not raw_output.strip():
        raise RuntimeError("OpenRouter Nemotron returned no text for the compilation output.")
    return raw_output, MODEL_NAME
