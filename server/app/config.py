import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sqlite_path: Path
    chroma_path: Path
    redis_url: str
    agent_checkpoint_path: Path | None = None
    openai_api_key: str | None = field(default=None, repr=False)
    openai_model: str = "gpt-4.1-mini"


def load_settings() -> Settings:
    data_dir = Path(os.getenv("APP_DATA_DIR", str(Path(__file__).parent / "data")))
    return Settings(
        data_dir=data_dir,
        sqlite_path=Path(os.getenv("SQLITE_PATH", str(data_dir / "sqlite.db"))),
        chroma_path=Path(os.getenv("CHROMA_PATH", str(data_dir / "chroma"))),
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        agent_checkpoint_path=Path(
            os.getenv("AGENT_CHECKPOINT_PATH", str(data_dir / "agent_checkpoints.db"))
        ),
        openai_api_key=os.getenv("OPENAI_API_KEY") or None,
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
    )
