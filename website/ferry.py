"""Check every choice in the Pages example against the application before publishing."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.last_ferry import ACTOR, KEEPERS, WORLD, adopt, checks, rules
from pcw.service import PCWService


@dataclass(frozen=True)
class Reading:
    passenger: str
    limit: int
    title: str
    reason: str


def _check(service: PCWService, revision: str, limit: int, questions: list[dict]) -> list[dict]:
    rows = service.query(WORLD, checks(limit, questions), revision=revision)["results"]
    if len(rows) != len(questions) or any(
        r["state"] != "answered" or not r["satisfiable"] or r["answer"] is None for r in rows
    ):
        raise ValueError("The ferry example needs complete answers in a satisfiable world")
    return rows


def _before(service: PCWService, revision: str, limit: int) -> Reading:
    questions = [
        {"name": name, "mode": "possible", "expr": expr}
        for name, expr in (
            ("阿禾能上船吗？", "上船(阿禾)"),
            ("云舟能上船吗？", "上船(云舟)"),
            ("能一起上船吗？", "上船(阿禾) and 上船(云舟)"),
            ("能由其他人上船吗？", "not 上船(阿禾) and not 上船(云舟)"),
        )
    ]
    rows = _check(service, revision, limit, questions)
    if [r["answer"] for r in rows] != [True, True, False, limit == 3]:
        raise ValueError("Check the opening of the ferry example against its rules")
    return Reading(
        "还没选",
        limit,
        "阿禾和云舟都有机会上船。",
        "谁上船，另一人就得守灯。两人不能一起走。"
        if limit == 2
        else "两人不能一起走。若有第三个人，船票也有可能落到那个人手里。",
    )


def _after(service: PCWService, revision: str, limit: int, passenger: str, other: str) -> Reading:
    question = {"name": f"{other}一定守灯吗？", "mode": "necessary", "expr": f"守灯({other})"}
    (row,) = _check(service, revision, limit, [question])
    if row["answer"] != (limit == 2):
        raise ValueError("The ferry conclusion has changed")
    if row["answer"]:
        return Reading(
            passenger,
            limit,
            f"{other}必须留下守灯。",
            f"{passenger}上了船，没法守灯。只考虑这两个人，就只剩下{other}了。",
        )
    # The explanation below needs a concrete counterexample, not merely a negative answer.
    witness = row["counterexample"]
    named = set(witness["named_objects"].values())
    if not any(person not in named for (person,) in witness["relations"]["守灯"]):
        raise ValueError("Missing the unregistered keeper in the counterexample")
    return Reading(
        passenger,
        limit,
        f"{other}不一定要守灯。",
        f"{passenger}照样上船，灯可以由一位没登记的人守。这个人只是一种可能，名册并没有改变。",
    )


def readings() -> Iterator[Reading]:
    """Use a separate temporary world per passenger and keep all solver data local."""
    for passenger, other in (KEEPERS, KEEPERS[::-1]):
        with TemporaryDirectory() as tmp:
            service = PCWService(Path(tmp) / "ferry.sqlite3")
            service.create_world(WORLD, "末班渡船", "灯塔", actor=ACTOR)
            old = adopt(service, "末班渡船的名册和规则。", rules())
            new = adopt(
                service,
                f"这一稿，{passenger}上船。",
                [{"kind": "fact", "name": "船票归属", "expr": f"上船({passenger})"}],
            )
            for limit in (2, 3):
                yield _after(service, new, limit, passenger, other)
                if passenger == KEEPERS[0]:
                    yield _before(service, old, limit)
