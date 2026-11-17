"""Общие сведения о стеках .NET: версии офлайн-пакетов и файлы решений.

dotnet и MSBuild здесь не вызываются: сборка идёт только в контейнере
agentos-sandbox:dotnet (см. sandbox/dotnet/agentos-dotnet).
"""

from __future__ import annotations

import uuid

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


NUGET_CONFIG = """<?xml version="1.0" encoding="utf-8"?>
<!-- Только офлайн-источник образа agentos-sandbox:dotnet: в контейнере нет сети. -->
<configuration>
  <packageSources>
    <clear />
    <add key="agentos-offline" value="/opt/agentos/nuget" />
  </packageSources>
</configuration>
"""
