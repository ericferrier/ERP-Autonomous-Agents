import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import chromadb
from fastapi import FastAPI
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from redis.asyncio import Redis

from agent.graph import AgentDependencies, build_agent_graph
from agent.llm import OpenAIAgentModel
from agent.runner import AgentRunner
from app.api import agent, cache, health, invoices, purchase_orders
from app.api.errors import register_error_handlers
from app.config import Settings, load_settings
from app.db.migrations import initialize_database

logging.basicConfig(level=logging.INFO)


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        resolved.data_dir.mkdir(parents=True, exist_ok=True)
        resolved.chroma_path.mkdir(parents=True, exist_ok=True)
        await initialize_database(resolved.sqlite_path)

        async with AsyncExitStack() as stack:
            redis = Redis.from_url(resolved.redis_url, decode_responses=True)
            stack.push_async_callback(redis.aclose)
            await redis.ping()
            chroma = await asyncio.to_thread(
                chromadb.PersistentClient,
                path=str(resolved.chroma_path),
            )
            await asyncio.to_thread(chroma.get_or_create_collection, "agent-memory")

            checkpoint_path = resolved.agent_checkpoint_path or resolved.data_dir / "agent_checkpoints.db"
            checkpointer = await stack.enter_async_context(
                AsyncSqliteSaver.from_conn_string(str(checkpoint_path))
            )
            model = (
                OpenAIAgentModel(resolved.openai_api_key, resolved.openai_model)
                if resolved.openai_api_key
                else None
            )
            app.state.redis = redis
            app.state.chroma = chroma
            app.state.agent_runner = AgentRunner(
                build_agent_graph(
                    AgentDependencies(sqlite_path=resolved.sqlite_path, planner=model, recovery=model),
                    checkpointer,
                )
            )
            yield

    app = FastAPI(title="Agentic ERP API", version="0.1.0", lifespan=lifespan)
    app.state.settings = resolved
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(cache.router)
    app.include_router(purchase_orders.router)
    app.include_router(invoices.router)
    app.include_router(agent.router)
    return app


app = create_app()
