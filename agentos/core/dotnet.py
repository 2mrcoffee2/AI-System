"""Общие сведения о стеках .NET: версии офлайн-пакетов и файлы решений.

dotnet и MSBuild здесь не вызываются: сборка идёт только в контейнере
agentos-sandbox:dotnet (см. sandbox/dotnet/agentos-dotnet).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

COPY_ROOT = "/tmp/agentos-dotnet-src/"
DIAGNOSTIC = re.compile(
    r"^\s*(?P<file>[^\s(][^(\n]*?)\((?P<line>\d+),(?P<col>\d+)\):\s+(?P<kind>error|warning)\s+"
    r"(?P<code>[A-Z]{2,}\d{3,5}):\s+(?P<message>.*?)(?:\s+\[[^\]\n]+\])?\s*$", re.MULTILINE)
PROJECT_ERROR = re.compile(r"^\s*(?P<file>\S+)\s*:\s+error\s+(?P<code>[A-Z]{2,}\d{3,5}):\s+(?P<message>.*?)"
                           r"(?:\s+\[[^\]\n]+\])?\s*$", re.MULTILINE)
TEST_SUMMARY = re.compile(r"(?:Passed|Failed)!\s+-\s+Failed:\s+(\d+),\s+Passed:\s+(\d+)")
FAILED_TEST = re.compile(r"^\s+Failed (?P<name>[\w.`<>,]+) \[", re.MULTILINE)


@dataclass
class Diagnostic:
    file: str
    line: int
    column: int
    code: str
    message: str

    def short(self) -> str:
        return f"{self.file}:{self.line}:{self.column} {self.code} {self.message}"


@dataclass
class DotnetOutput:
    diagnostics: list[Diagnostic] = field(default_factory=list)
    passed: int = 0
    failed: int = 0
    failed_tests: list[str] = field(default_factory=list)
    restore_failed: bool = False
    build_ok: bool = False
    test_ok: bool = False


COPY_ROOTS = (COPY_ROOT, "/tmp/agentos-unity-src/", "/work/")


def relative(path: str) -> str:
    """Путь относительно проекта: без каталога копии в контейнере."""
    for root in COPY_ROOTS:
        if path.startswith(root):
            return path[len(root):]
    return path


def parse_output(text: str) -> DotnetOutput:
    """Разобрать вывод agentos-dotnet: ошибки компилятора и итоги тестов."""
    result = DotnetOutput(restore_failed="restore=failed" in text, build_ok="build=ok" in text,
                          test_ok="test=ok" in text)
    seen = set()
    for match in DIAGNOSTIC.finditer(text):
        if match.group("kind") != "error":
            continue
        item = Diagnostic(relative(match.group("file").strip()), int(match.group("line")),
                          int(match.group("col")), match.group("code"), match.group("message").strip())
        key = (item.file, item.line, item.column, item.code)
        if key not in seen:
            seen.add(key)
            result.diagnostics.append(item)
    for match in PROJECT_ERROR.finditer(text):
        if DIAGNOSTIC.match(match.group(0)):
            continue
        key = (match.group("file"), 0, 0, match.group("code"))
        if key not in seen:
            seen.add(key)
            result.diagnostics.append(Diagnostic(relative(match.group("file")), 0, 0, match.group("code"),
                                                 match.group("message").strip()[:300]))
    for failed, passed in TEST_SUMMARY.findall(text):
        result.failed += int(failed)
        result.passed += int(passed)
    result.failed_tests = list(dict.fromkeys(FAILED_TEST.findall(text)))
    return result


def summarize(text: str, limit: int = 20) -> str:
    """Короткий текст для модели: ошибки вида файл:строка:столбец CSxxxx и упавшие тесты."""
    parsed = parse_output(text)
    lines = [line.removeprefix("AGENTOS-UNITY: ") for line in text.splitlines()
             if line.startswith(("AGENTOS-UNITY: Источник", "AGENTOS-UNITY: error="))]
    if parsed.restore_failed:
        lines.append("Restore не прошёл: используйте только пакеты офлайн-источника "
                     + ", ".join(f"{name} {version}" for name, version in PACKAGES.items()) + ".")
    if parsed.diagnostics:
        lines.append(f"Ошибки сборки ({len(parsed.diagnostics)}):")
        lines += ["- " + item.short() for item in parsed.diagnostics[:limit]]
        if len(parsed.diagnostics) > limit:
            lines.append(f"- … ещё {len(parsed.diagnostics) - limit}")
    if parsed.failed_tests:
        lines.append(f"Упавшие тесты ({parsed.failed}): " + ", ".join(parsed.failed_tests[:limit]))
        for block in re.findall(r"Error Message:\s*\n(.*?)(?:\n\s*Stack Trace:)", text, re.DOTALL)[:5]:
            lines.append("  " + " ".join(block.split())[:300])
    if parsed.build_ok and not parsed.failed_tests:
        lines.append(f"Сборка прошла. Тестов пройдено: {parsed.passed}.")
        if parsed.passed < 1:
            lines.append("Нужен хотя бы один тест xUnit в проекте *.Tests.")
    return "\n".join(lines) or text[-1500:]

# Пакеты офлайн-источника образа. Версии закреплены: в контейнере нет сети,
# поэтому проекты должны ссылаться ровно на эти версии.
PACKAGES = {
    "Microsoft.NET.Test.Sdk": "17.11.1",
    "xunit": "2.9.2",
    "xunit.runner.visualstudio": "2.8.2",
    "Microsoft.CodeAnalysis.NetAnalyzers": "8.0.0",
}
CSHARP_PROJECT_TYPE = "FAE04EC0-301F-11D3-BF4B-00C04F79EFBC"


def project_guid(name: str) -> str:
    """Стабильный GUID проекта по имени, чтобы шаблон был воспроизводимым."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "agentos:" + name)).upper()


def solution_text(projects: list[tuple[str, str]]) -> str:
    """Текст .sln для пар (имя, путь к .csproj с прямыми слешами)."""
    lines = ["", "Microsoft Visual Studio Solution File, Format Version 12.00", "# Visual Studio Version 17",
             "VisualStudioVersion = 17.0.31903.59", "MinimumVisualStudioVersion = 10.0.40219.1"]
    for name, path in projects:
        windows_path = path.replace("/", "\\")
        lines += [f'Project("{{{CSHARP_PROJECT_TYPE}}}") = "{name}", "{windows_path}", "{{{project_guid(name)}}}"',
                  "EndProject"]
    lines += ["Global", "\tGlobalSection(SolutionConfigurationPlatforms) = preSolution",
              "\t\tDebug|Any CPU = Debug|Any CPU", "\t\tRelease|Any CPU = Release|Any CPU", "\tEndGlobalSection",
              "\tGlobalSection(ProjectConfigurationPlatforms) = postSolution"]
    for name, _ in projects:
        guid = project_guid(name)
        for config in ("Debug", "Release"):
            lines += [f"\t\t{{{guid}}}.{config}|Any CPU.ActiveCfg = {config}|Any CPU",
                      f"\t\t{{{guid}}}.{config}|Any CPU.Build.0 = {config}|Any CPU"]
    lines += ["\tEndGlobalSection", "EndGlobal", ""]
    return "\n".join(lines)


def library_project(target: str = "net8.0", lang_version: str | None = None) -> str:
    extra = f"\n    <LangVersion>{lang_version}</LangVersion>" if lang_version else ""
    return f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>{target}</TargetFramework>{extra}
    <Nullable>enable</Nullable>
    <ImplicitUsings>{"enable" if target.startswith("net8") else "disable"}</ImplicitUsings>
    <EnableNETAnalyzers>true</EnableNETAnalyzers>
    <AnalysisLevel>8.0-recommended</AnalysisLevel>
    <TreatWarningsAsErrors>true</TreatWarningsAsErrors>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Microsoft.CodeAnalysis.NetAnalyzers" Version="{PACKAGES['Microsoft.CodeAnalysis.NetAnalyzers']}" PrivateAssets="all" />
  </ItemGroup>
</Project>
"""


def test_project(library: str) -> str:
    packages = "\n".join(
        f'    <PackageReference Include="{name}" Version="{PACKAGES[name]}" />'
        for name in ("Microsoft.NET.Test.Sdk", "xunit", "xunit.runner.visualstudio"))
    return f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFramework>net8.0</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
    <IsPackable>false</IsPackable>
    <IsTestProject>true</IsTestProject>
  </PropertyGroup>
  <ItemGroup>
{packages}
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="../{library}/{library}.csproj" />
  </ItemGroup>
</Project>
"""


def identifier(name: str) -> str:
    """Имя проекта C# из названия проекта Agent-OS: латиница и цифры, с заглавной буквы."""
    words = re.findall(r"[A-Za-z0-9]+", name)
    result = "".join(word[:1].upper() + word[1:] for word in words)
    return result if result and not result[0].isdigit() else "Project" + result


def csharp_template(name: str) -> dict[str, str]:
    """Файлы шаблона: .sln, библиотека, проект xUnit с одним тестом."""
    lib = identifier(name)
    tests = lib + ".Tests"
    return {
        f"{lib}.sln": solution_text([(lib, f"{lib}/{lib}.csproj"), (tests, f"{tests}/{tests}.csproj")]),
        f"{lib}/{lib}.csproj": library_project(),
        f"{lib}/Greeting.cs": f"""namespace {lib};

/// <summary>Пример кода библиотеки; замените своим.</summary>
public static class Greeting
{{
    /// <summary>Приветствие по имени.</summary>
    public static string For(string name) => $"Привет, {{name}}!";
}}
""",
        f"{tests}/{tests}.csproj": test_project(lib),
        f"{tests}/GreetingTests.cs": f"""using {lib};
using Xunit;

namespace {tests};

public class GreetingTests
{{
    [Fact]
    public void GreetsByName()
    {{
        Assert.Equal("Привет, Мир!", Greeting.For("Мир"));
    }}
}}
""",
        ".gitignore": "bin/\nobj/\n.vs/\n*.user\n",
        "README.md": f"# {name}\n\nБиблиотека C# (.NET 8) и тесты xUnit. Проверка в Agent-OS: `agentos-dotnet test`"
                     " (в контейнере без сети, пакеты только из офлайн-источника образа).\n",
    }


NUGET_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<!-- Только офлайн-источник образа agentos-sandbox:dotnet: в контейнере нет сети. -->
<configuration>
  <packageSources>
    <clear />
    <add key="agentos-offline" value="/opt/agentos/nuget" />
  </packageSources>
</configuration>
"""
