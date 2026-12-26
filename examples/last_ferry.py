"""Run the last-ferry example in a new temporary world. No model or server needed."""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from pcw.service import PCWService

WORLD = "last-ferry"
ACTOR = "ferry-example"
KEEPERS = ("阿禾", "云舟")


def checks(limit: int, questions: list[dict]) -> dict:
    return {
        "profile": "static-v1",
        "limits": {
            "objects": {"人": limit},
            "max_interpretations": 1_000,
            "max_operations": 100_000,
        },
        "questions": questions,
    }


def rules() -> list[dict]:
    return [
        {"kind": "type", "name": "人"},
        *({"kind": "object", "name": name, "type": "人"} for name in KEEPERS),
        *(
            {
                "kind": "relation",
                "name": relation,
                "temporal": "static",
                "parameters": [{"name": "谁", "type": "人"}],
            }
            for relation in ("上船", "守灯")
        ),
        {"kind": "constraint", "name": "仅一人上船", "expr": "exists_one x: 人 . (上船(x))"},
        {"kind": "constraint", "name": "灯不能熄", "expr": "exists x: 人 . (守灯(x))"},
        {
            "kind": "constraint",
            "name": "不能分身",
            "expr": "forall x: 人 . (上船(x) => not 守灯(x))",
        },
    ]


def adopt(service: PCWService, text: str, items: list[dict]) -> str:
    world = service.read(WORLD)
    proposal = {
        "schema_version": "pcw-static-1",
        "base": world["revision"],
        "scope": world["scope"],
        "source": text,
        "changes": [{"op": "add", "item": item} for item in items],
        "checks": checks(3, []),
    }
    candidate = service.submit(WORLD, proposal, actor=ACTOR)
    if not candidate["report"]["eligible"]:
        raise RuntimeError(candidate["report"]["blockers"])
    return service.accept(WORLD, candidate["id"], actor=ACTOR)["revision"]


def show_answers(service: PCWService, revision: str, limit: int, questions: list[dict]) -> None:
    result = service.query(WORLD, checks(limit, questions), revision=revision, actor=ACTOR)
    for row in result["results"]:
        answer = {True: "是", False: "否", None: "未定"}[row["answer"]]
        print(f"  {row['question']['name']}　{answer}")
        if row["state"] != "answered":
            raise RuntimeError(row["reason"])


def run(service: PCWService, passenger: str) -> None:
    other = next(name for name in KEEPERS if name != passenger)
    service.create_world(WORLD, "末班渡船", "灯塔", actor=ACTOR)
    opening = "港口只登记了阿禾和云舟。今夜恰有一人上船，至少一人守灯。上船的人不能守灯。"
    print(opening)
    original = adopt(service, opening, rules())
    joint = "上船(阿禾) and 上船(云舟)"
    print("\n还没写下乘客的名字，先问有哪些可能。")
    show_answers(
        service,
        original,
        2,
        [
            {"name": f"{name}能上船吗？", "mode": "possible", "expr": f"上船({name})"}
            for name in KEEPERS
        ]
        + [{"name": "两人能一起上船吗？", "mode": "possible", "expr": joint}],
    )

    decision = f"这一稿，{passenger}上船。"
    print(f"\n{decision}")
    revised = adopt(
        service, decision, [{"kind": "fact", "name": "船票归属", "expr": f"上船({passenger})"}]
    )
    question = [{"name": f"{other}一定守灯吗？", "mode": "necessary", "expr": f"守灯({other})"}]
    for limit in (2, 3):
        print(f"最多考虑 {limit} 人")
        show_answers(service, revised, limit, question)

    print("\n回到选人之前的版本，仍然只考虑两人。")
    show_answers(service, original, 2, question)


if __name__ == "__main__":
    parser = ArgumentParser(description="给末班船选一位乘客，看谁必须留下守灯。")
    parser.add_argument("--passenger", choices=KEEPERS, default=KEEPERS[0])
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pcw-ferry-") as folder:
        run(PCWService(Path(folder) / "ferry.sqlite3"), args.passenger)
