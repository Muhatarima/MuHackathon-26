from app.llm_gemini import generate_json

def ask_claude(prompt: str, system: str = "You are a helpful assistant.", max_tokens: int = 1000) -> str:
    return generate_json(system, prompt, json_mode=False)
