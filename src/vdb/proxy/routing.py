"""Replica readiness and health observations owned by the proxy event loop."""

from dataclasses import dataclass
from collections.abc import Callable
from random import Random
from typing import Literal

from .config import NodeConfig, ProxyConfig


Readiness = Literal["unverified", "up", "down"]
HealthSource = Literal["poll", "response"]


@dataclass(frozen=True)
class HealthObservation:
    score: float
    sequence: int
    source: HealthSource
    received_at: float

    def age_ms(self, now: float) -> float:
        return (now - self.received_at) * 1000


@dataclass(frozen=True)
class NodeView:
    node_id: str
    inflight: int
    health: float | None
    health_age_ms: float | None


@dataclass(frozen=True)
class Decision:
    node_id: str | None
    candidates: tuple[str, ...] = ()
    rule: str | None = None


class Router:
    def __init__(self, config: ProxyConfig):
        self.config = config
        self.cursor = 0
        self.random = Random(config.seed)

    def choose(self, eligible: tuple[NodeView, ...]) -> Decision:
        if not eligible:
            return Decision(None)
        if len(eligible) == 1:
            node_id = eligible[0].node_id
            return Decision(node_id, (node_id,), "only_node")
        policy = self.config.policy
        if policy == "round_robin":
            node_id = eligible[self.cursor % len(eligible)].node_id
            self.cursor += 1
            return Decision(node_id, (node_id,), "round_robin")

        first, second = self.random.sample(eligible, 2)
        candidates = (first.node_id, second.node_id)
        gap = first.inflight - second.inflight
        tolerant = policy == "health_p2c_tolerant"
        health_tolerance = 1 if tolerant else 0
        if policy != "p2c_inflight" and abs(gap) <= health_tolerance:
            health = self.config.health
            if (first.health is not None and second.health is not None
                    and first.health_age_ms <= health.stale_after_ms
                    and second.health_age_ms <= health.stale_after_ms
                    and abs(first.health - second.health) > health.deadband):
                chosen = first if first.health > second.health else second
                rule = "higher_health_within_inflight_tolerance" if tolerant else "higher_health"
                return Decision(chosen.node_id, candidates, rule)
        if gap:
            chosen = first if gap < 0 else second
            return Decision(chosen.node_id, candidates, "fewer_inflight")
        return Decision(first.node_id, candidates, "sampled_first")


@dataclass
class Node:
    config: NodeConfig
    on_transition: Callable[[dict], None]
    state: Readiness = "unverified"
    reason: str | None = "starting"
    run_id: str | None = None
    revision: int = 0
    inflight: int = 0
    poll_failures: int = 0
    health: HealthObservation | None = None

    def transition(self, state: Readiness, reason: str | None, *, verified_run_id: str | None = None):
        previous_state, previous_run_id, previous_reason = self.state, self.run_id, self.reason
        new_run = verified_run_id is not None and verified_run_id != self.run_id
        if state != self.state or new_run:
            self.revision += 1
        if new_run:
            # Each process starts its own sequence of health samples.
            self.run_id = verified_run_id
            self.health = None
        self.state, self.reason = state, reason
        if state != previous_state or reason != previous_reason or new_run:
            self.on_transition({
                "node_id": self.config.id,
                "from_state": previous_state,
                "to_state": state,
                "previous_run_id": previous_run_id,
                "run_id": self.run_id,
                "reason": reason,
            })

    def observe_health(self, score: object, sequence: int, source: HealthSource, received_at: float):
        if type(score) not in (int, float) or not 0 <= score <= 100:
            return
        # A repeated sample keeps its old timestamp, so it still ages.
        if sequence <= 0 or (self.health is not None and sequence <= self.health.sequence):
            return
        self.health = HealthObservation(float(score), sequence, source, received_at)

    def view(self, now: float) -> NodeView:
        health = self.health
        return NodeView(self.config.id, self.inflight, health.score if health else None,
                        health.age_ms(now) if health else None)

    def snapshot(self, now: float) -> dict:
        observation = self.health
        return {
            "node_id": self.config.id,
            "url": self.config.url,
            "state": self.state,
            "reason": self.reason,
            "run_id": self.run_id,
            "inflight": self.inflight,
            "health": observation.score if observation else None,
            "health_seq": observation.sequence if observation else None,
            "health_age_ms": observation.age_ms(now) if observation else None,
            "health_source": observation.source if observation else None,
            "poll_failures": self.poll_failures,
        }
