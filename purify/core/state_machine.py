"""Explicit operation state machine preventing invalid transitions."""

from __future__ import annotations

from enum import Enum
import threading
from typing import Callable


class OperationState(str, Enum):
    IDLE = "idle"
    SCANNING = "scanning"
    ANALYZING = "analyzing"
    READY = "ready"
    PREVIEWING = "previewing"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    AWAITING_AUTHENTICATION = "awaiting_authentication"
    EXECUTING = "executing"
    VERIFYING = "verifying"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


ALLOWED_TRANSITIONS: dict[OperationState, frozenset[OperationState]] = {
    OperationState.IDLE: frozenset({
        OperationState.SCANNING,
        OperationState.PREVIEWING,
    }),
    OperationState.SCANNING: frozenset({
        OperationState.ANALYZING,
        OperationState.READY,
        OperationState.CANCELLED,
        OperationState.FAILED,
    }),
    OperationState.ANALYZING: frozenset({
        OperationState.READY,
        OperationState.CANCELLED,
        OperationState.FAILED,
    }),
    OperationState.READY: frozenset({
        OperationState.SCANNING,
        OperationState.PREVIEWING,
        OperationState.IDLE,
    }),
    OperationState.PREVIEWING: frozenset({
        OperationState.AWAITING_CONFIRMATION,
        OperationState.READY,
        OperationState.CANCELLED,
        OperationState.IDLE,
    }),
    OperationState.AWAITING_CONFIRMATION: frozenset({
        OperationState.AWAITING_AUTHENTICATION,
        OperationState.EXECUTING,
        OperationState.CANCELLED,
        OperationState.READY,
    }),
    OperationState.AWAITING_AUTHENTICATION: frozenset({
        OperationState.EXECUTING,
        OperationState.CANCELLED,
        OperationState.FAILED,
    }),
    OperationState.EXECUTING: frozenset({
        OperationState.VERIFYING,
        OperationState.COMPLETED,
        OperationState.CANCELLED,
        OperationState.FAILED,
    }),
    OperationState.VERIFYING: frozenset({
        OperationState.COMPLETED,
        OperationState.FAILED,
    }),
    OperationState.COMPLETED: frozenset({
        OperationState.SCANNING,
        OperationState.IDLE,
        OperationState.READY,
    }),
    OperationState.CANCELLED: frozenset({
        OperationState.SCANNING,
        OperationState.IDLE,
        OperationState.READY,
    }),
    OperationState.FAILED: frozenset({
        OperationState.SCANNING,
        OperationState.IDLE,
        OperationState.READY,
    }),
}


class InvalidStateTransition(RuntimeError):
    """Raised when attempting an illegal operation state transition."""


class OperationStateMachine:
    """Thread-safe operation state machine with listener notifications."""

    def __init__(self, initial: OperationState = OperationState.IDLE) -> None:
        self._lock = threading.Lock()
        self._state = initial
        self._listeners: list[Callable[[OperationState, OperationState], None]] = []

    @property
    def state(self) -> OperationState:
        with self._lock:
            return self._state

    @property
    def is_busy(self) -> bool:
        return self.state in {
            OperationState.SCANNING,
            OperationState.ANALYZING,
            OperationState.AWAITING_AUTHENTICATION,
            OperationState.EXECUTING,
            OperationState.VERIFYING,
        }

    def add_listener(self, callback: Callable[[OperationState, OperationState], None]) -> None:
        with self._lock:
            self._listeners.append(callback)

    def can_transition(self, target: OperationState) -> bool:
        with self._lock:
            return target in ALLOWED_TRANSITIONS[self._state]

    def transition(self, target: OperationState) -> OperationState:
        with self._lock:
            current = self._state
            if target not in ALLOWED_TRANSITIONS[current]:
                raise InvalidStateTransition(
                    f"Cannot transition from {current.value!r} to {target.value!r}"
                )
            self._state = target
            listeners = list(self._listeners)
        for cb in listeners:
            cb(current, target)
        return target
