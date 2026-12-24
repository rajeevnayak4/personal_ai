from fastapi import APIRouter

from . import (agents, conversations, dashboard, database, developer, documents, knowledge, memories, models, profile,
               projects, settings, system, tasks)

router = APIRouter(prefix="/api")
for module in (system, profile, settings, dashboard, database, conversations, models, memories, knowledge, documents, tasks, projects, agents, developer):
    router.include_router(module.router)
