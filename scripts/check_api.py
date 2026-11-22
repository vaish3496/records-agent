"""Smoke-test the configured LLM API keys with one tiny request each.

Usage: uv run python scripts/check_api.py
"""
import os

from dotenv import load_dotenv

load_dotenv()

PROMPT = "Reply with exactly: ok"


def check_openrouter() -> None:
    from langchain_openai import ChatOpenAI

    llm = ChatOpenAI(
        model="anthropic/claude-sonnet-5.5",
        base_url="https://openrouter.ai/api/v1",
        api_key=os.environ["OPEN_ROUTER_API_KEY"],
        max_tokens=10,
    )
    print("OpenRouter (anthropic/claude-sonnet-5.5):", llm.invoke(PROMPT).content)


def check_anthropic() -> None:
    from langchain_anthropic import ChatAnthropic

    llm = ChatAnthropic(model="claude-sonnet-5-5", max_tokens=10)
    print("Anthropic (claude-sonnet-5-5):", llm.invoke(PROMPT).content)


if __name__ == "__main__":
    for name, env_var, check in [
        ("OpenRouter", "OPEN_ROUTER_API_KEY", check_openrouter),
        ("Anthropic", "ANTHROPIC_API_KEY", check_anthropic),
    ]:
        if not os.environ.get(env_var):
            print(f"{name}: skipped ({env_var} not set)")
            continue
        try:
            check()
        except Exception as e:  # report and keep checking the other provider
            print(f"{name}: FAILED - {type(e).__name__}: {e}")
