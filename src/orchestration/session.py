from src.memory.store import SqliteStore
from src.schemas.desk import AgentDeskConfig, RunPolicy


def start_session(store: SqliteStore, owner_id: str) -> bool:
    return store.set_session_open(owner_id, True)


def end_session(store: SqliteStore, owner_id: str) -> bool:
    return store.set_session_open(owner_id, False)


def desk_may_run(store: SqliteStore, desk: AgentDeskConfig) -> bool:
    if desk.run_policy == RunPolicy.ALWAYS_ON:
        return True
    return store.is_session_open(desk.owner_id)
