"""T18.5: правила Unity — плохой и хороший пример на каждое правило."""

import pytest

from agentos.agent.engine import TaskService
from agentos.core import stacks
from agentos.core.config import Config
from agentos.core.router import ChatResult
from agentos.core.unity_rules import check_project, check_sources, strip_code
from agentos.tools import DockerExecutor
from agentos.tools.sandbox import ExecResult


def rules(source: str, extra: dict[str, str] | None = None) -> list[str]:
    files = {"Assets/Scripts/Test.cs": source, **(extra or {})}
    return [violation.rule for violation in check_sources(files)]


CASES = {
    "unity-cache-lookups": (
        """using UnityEngine;
public class Follow : MonoBehaviour {
    private void Update() {
        var body = GetComponent<Rigidbody>();
        var target = GameObject.Find("Player");
        transform.LookAt(Camera.main.transform);
    }
}""",
        """using UnityEngine;
public class Follow : MonoBehaviour {
    [SerializeField] private Transform target;
    private Rigidbody body;
    private Camera view;
    private void Awake() { body = GetComponent<Rigidbody>(); view = Camera.main; }
    private void Update() { transform.LookAt(target); }
}"""),
    "unity-new-monobehaviour": (
        """using UnityEngine;
public class Enemy : MonoBehaviour { }
public class Boss : Enemy { }
public class Spawner : MonoBehaviour {
    private void Start() { var boss = new Boss(); }
}""",
        """using UnityEngine;
public class Enemy : MonoBehaviour { }
public class Spawner : MonoBehaviour {
    private void Start() { gameObject.AddComponent<Enemy>(); var list = new System.Collections.Generic.List<int>(); }
}"""),
    "unity-main-thread": (
        """using System.Threading.Tasks;
using UnityEngine;
public class Loader : MonoBehaviour {
    private void Start() { Task.Run(() => { transform.position = Vector3.zero; }); }
}""",
        """using System.Threading.Tasks;
using UnityEngine;
public class Loader : MonoBehaviour {
    private int result;
    private void Start() { Task.Run(() => { result = Compute(); }); }
    private static int Compute() => 42;
    private void Update() { transform.position = Vector3.one * result; }
}"""),
    "unity-serialize-field": (
        """using UnityEngine;
public class Mover : MonoBehaviour {
    public float speed = 5f;
}""",
        """using UnityEngine;
public class Mover : MonoBehaviour {
    [SerializeField] private float speed = 5f;
    public const float MaxSpeed = 10f;
    public static int Count;
    public float Speed => speed;
    public float Accel { get; private set; }
    public event System.Action Moved;
    public void Move() { }
}
public class Plain { public int value; }"""),
    "unity-unsubscribe": (
        """using UnityEngine;
public class Hud : MonoBehaviour {
    [SerializeField] private Health health;
    private void OnEnable() {
        health.Changed += OnChanged;
        health.Died += () => Debug.Log("x");
        StartCoroutine(Blink());
    }
    private void OnChanged(int value) { }
    private System.Collections.IEnumerator Blink() { yield return null; }
}
public class Health : MonoBehaviour {
    public event System.Action<int> Changed;
    public event System.Action Died;
}""",
        """using UnityEngine;
public class Hud : MonoBehaviour {
    [SerializeField] private Health health;
    private Coroutine blink;
    private int score;
    private void OnEnable() {
        health.Changed += OnChanged;
        score += 10;
        blink = StartCoroutine(Blink());
    }
    private void OnDisable() {
        health.Changed -= OnChanged;
        StopCoroutine(blink);
    }
    private void OnChanged(int value) { }
    private System.Collections.IEnumerator Blink() { yield return null; }
}
public class Health : MonoBehaviour {
    public event System.Action<int> Changed;
}"""),
    "unity-object-pool": (
        """using UnityEngine;
public class Gun : MonoBehaviour {
    [SerializeField] private GameObject bullet;
    private void Update() { if (Input.GetButton("Fire1")) Instantiate(bullet, transform.position, transform.rotation); }
}""",
        """using UnityEngine;
using UnityEngine.Pool;
public class Gun : MonoBehaviour {
    [SerializeField] private GameObject bullet;
    private ObjectPool<GameObject> pool;
    private void Awake() { pool = new ObjectPool<GameObject>(() => Instantiate(bullet)); }
    private void Update() { if (Input.GetButton("Fire1")) pool.Get().SetActive(true); }
}"""),
    "unity-null-operators": (
        """using UnityEngine;
public class Door : MonoBehaviour {
    [SerializeField] private Animator animator;
    private Rigidbody body;
    private void Open() {
        animator?.SetTrigger("Open");
        body = body ?? GetComponent<Rigidbody>();
        GetComponent<AudioSource>()?.Play();
    }
}""",
        """using UnityEngine;
public class Door : MonoBehaviour {
    [SerializeField] private Animator animator;
    private string label;
    private void Open() {
        if (animator != null) animator.SetTrigger("Open");
        label = label ?? "door";
        var text = label?.Trim();
    }
}"""),
}


@pytest.mark.parametrize("rule", sorted(CASES))
def test_rule_flags_bad_and_accepts_good(rule):
    bad, good = CASES[rule]
    assert rule in rules(bad), f"{rule} не найдено в плохом примере"
    assert rules(good) == [], f"ложное срабатывание: {rules(good)}"


def test_rule_details_point_to_line_and_fix():
    violations = check_sources({"Assets/Scripts/Test.cs": CASES["unity-cache-lookups"][0]})
    assert [(item.line, item.rule) for item in violations] == [
        (4, "unity-cache-lookups"), (5, "unity-cache-lookups"), (6, "unity-cache-lookups")]
    assert "Awake/Start" in violations[0].message
    assert violations[0].text().startswith("Assets/Scripts/Test.cs:4 [unity-cache-lookups] GetComponent")
    lambdas = check_sources({"a.cs": CASES["unity-unsubscribe"][0]})
    assert len(lambdas) == 3 and {item.line for item in lambdas} == {5, 6, 7}


def test_comments_and_strings_are_ignored():
    source = """using UnityEngine;
public class Note : MonoBehaviour {
    // public float speed; GetComponent<Rigidbody>() в Update
    private void Update() { Debug.Log("GetComponent<Rigidbody>() ?? Camera.main"); /* Instantiate( */ }
}"""
    assert rules(source) == []
    assert strip_code('a = "x // y"; // z\nb').count("\n") == 1


def test_project_scan_skips_editor_tests_and_symlinks(tmp_path):
    scripts = tmp_path / "Assets" / "Scripts"
    (scripts / "Editor").mkdir(parents=True)
    (scripts / "Mover.cs").write_text(CASES["unity-serialize-field"][0], encoding="utf-8")
    (scripts / "Editor" / "Tool.cs").write_text(CASES["unity-serialize-field"][0], encoding="utf-8")
    outside = tmp_path / "outside.cs"
    outside.write_text(CASES["unity-object-pool"][0], encoding="utf-8")
    (scripts / "Link.cs").symlink_to(outside)
    found = check_project(tmp_path)
    assert [(item.file, item.rule) for item in found] == [("Assets/Scripts/Mover.cs", "unity-serialize-field")]
    assert stacks.static_issues(stacks.get("unity"), tmp_path)[0].startswith("Assets/Scripts/Mover.cs:3")
    assert stacks.static_issues(stacks.get("csharp"), tmp_path) == []


def test_engine_returns_rule_violations_as_remarks(tmp_path):
    """Компиляция прошла, но правило нарушено: модель получает замечание и исправляет код."""
    bad, good = CASES["unity-serialize-field"]

    class Model:
        cfg = Config.model_validate({"roles": {"coder": {"model": "f"}, "heavy": {"model": "f"}},
                                     "sandbox": {"mode": "docker"}})

        def __init__(self):
            self.calls, self.prompts = 0, []

        def role(self, _name):
            return self.cfg.roles["coder"]

        def chat(self, role, messages, tools=None, schema=None, **_kwargs):
            self.prompts.append(messages)
            if schema is not None:
                return ChatResult(role, "f", "{}", parsed=schema.model_validate({"pass": True, "issues": []}))
            self.calls += 1
            message = {"role": "assistant", "content": ""}
            write = {2: bad, 4: good}.get(self.calls)
            if write is not None:
                message["tool_calls"] = [{"function": {"name": "write_file", "arguments": {
                    "path": "Assets/Scripts/Mover.cs", "content": write}}}]
            elif self.calls > 2:
                message["tool_calls"] = [{"function": {"name": "finish", "arguments": {"success": True, "summary": "ok"}}}]
            return ChatResult(role, "f", "", raw={"message": message})

    class Executor(DockerExecutor):
        def __init__(self, ws):
            super().__init__(ws, "agentos-sandbox:dotnet")

        def run(self, cmd, timeout_s):
            return ExecResult(0, "AGENTOS-UNITY: references=stubs\nAGENTOS-UNITY: compile=ok\n", "")

    model = Model()
    service = TaskService(model, tmp_path / "data")
    task = service.run("Движение", executor_factory=Executor, stack="unity", use_memory=False, max_steps=10)
    assert service.store.task(task)["status"] == "done"
    remarks = [message["content"] for prompt in model.prompts for message in prompt
               if message["role"] == "user" and "Замечания правил Unity" in message["content"]]
    assert remarks and "Assets/Scripts/Mover.cs:3 [unity-serialize-field]" in remarks[0]
    assert any(event["component"] == "static_check" for event in service.store.events(task))
