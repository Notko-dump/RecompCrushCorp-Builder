#!/usr/bin/env python3
"""Post-processes an AssetRipper-exported Unity project for Linux64 / Android builds."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

MONO_PINVOKE_ATTR_RE = re.compile(
    r"^\s*\[Unity\.Entities\.MonoPInvokeCallback\([^\n]+\)\]\s*\r?\n",
    re.MULTILINE,
)
DOTS_GEN_ATTR_RE = re.compile(
    r"^\s*\[Unity\.Jobs\.DOTSCompilerGenerated\]\s*\r?\n",
    re.MULTILINE,
)
SHLWAPI_DECL_RE = re.compile(
    r'\s*\[DllImport\("shlwapi\.dll"[^\]]*\)\]\s*\r?\n\s*private static extern int StrCmpLogicalW\(string psz1, string psz2\);\s*\r?\n',
    re.MULTILINE,
)

NATURAL_COMPARE_REPLACEMENT = """
\tprivate static int StrCmpLogicalW(string left, string right)
\t{
\t\tif (ReferenceEquals(left, right)) return 0;
\t\tif (left == null) return -1;
\t\tif (right == null) return 1;
\t\tint i = 0, j = 0;
\t\twhile (i < left.Length && j < right.Length)
\t\t{
\t\t\tif (char.IsDigit(left[i]) && char.IsDigit(right[j]))
\t\t\t{
\t\t\t\twhile (i < left.Length && left[i] == '0') i++;
\t\t\t\twhile (j < right.Length && right[j] == '0') j++;
\t\t\t\tint si = i, sj = j;
\t\t\t\twhile (i < left.Length && char.IsDigit(left[i])) i++;
\t\t\t\twhile (j < right.Length && char.IsDigit(right[j])) j++;
\t\t\t\tint ld = (i - si).CompareTo(j - sj);
\t\t\t\tif (ld != 0) return ld;
\t\t\t\tfor (int k = 0; k < i - si; k++)
\t\t\t\t{
\t\t\t\t\tint dd = left[si + k].CompareTo(right[sj + k]);
\t\t\t\t\tif (dd != 0) return dd;
\t\t\t\t}
\t\t\t\tcontinue;
\t\t\t}
\t\t\tint cd = char.ToUpperInvariant(left[i]).CompareTo(char.ToUpperInvariant(right[j]));
\t\t\tif (cd != 0) return cd;
\t\t\ti++;
\t\t\tj++;
\t\t}
\t\treturn (left.Length - i).CompareTo(right.Length - j);
\t}
"""

REQUIRED_PACKAGES = {
    "com.unity.2d.spriteshape": "10.1.1",
    "com.unity.addressables": "2.3.1",
    "com.unity.ai.navigation": "2.0.5",
    "com.unity.animation.rigging": "1.3.1",
    "com.unity.burst": "1.8.31",
    "com.unity.cinemachine": "3.1.2",
    "com.unity.collections": "2.7.1",
    "com.unity.entities": "1.5.0",
    "com.unity.entities.graphics": "1.5.0",
    "com.unity.inputsystem": "1.18.0",
    "com.unity.mathematics": "1.3.3",
    "com.unity.nuget.newtonsoft-json": "3.2.1",
    "com.unity.physics": "1.5.0",
    "com.unity.postprocessing": "3.4.0",
    "com.unity.probuilder": "6.1.4",
    "com.unity.render-pipelines.universal": "17.0.3",
    "com.unity.timeline": "1.8.7",
    "com.unity.ugui": "2.0.0",
    "com.unity.visualeffectgraph": "17.0.3",
    "com.unity.visualscripting": "1.9.13",
    "com.unity.xr.interaction.toolkit": "3.7.0",
    "jp.lilxyzw.liltoon": "https://github.com/lilxyzw/lilToon.git?path=Assets/lilToon#1.8.5",
}

FORCE_UPGRADE_PACKAGES = {
    "com.unity.burst": "1.8.31",
    "com.unity.collections": "2.7.1",
    "com.unity.entities": "1.5.0",
    "com.unity.entities.graphics": "1.5.0",
    "com.unity.physics": "1.5.0",
}


def patch_scripts(assets_dir: Path) -> None:
    for pattern in ("AssemblyTypeRegistry.cs*", "__JobReflectionRegistrationOutput__*.cs*", "__UnmanagedPostProcessorOutput__*.cs*"):
        for match in assets_dir.rglob(pattern):
            match.unlink()
            print(f"Removed DOTS codegen file: {match}")

    for cs_file in assets_dir.rglob("*.cs"):
        text = cs_file.read_text(encoding="utf-8", errors="replace")
        updated = MONO_PINVOKE_ATTR_RE.sub("", text)
        updated = DOTS_GEN_ATTR_RE.sub("", updated)
        if cs_file.name == "SaveLoadMenu.cs":
            updated = SHLWAPI_DECL_RE.sub(NATURAL_COMPARE_REPLACEMENT, updated)
        if updated != text:
            cs_file.write_text(updated, encoding="utf-8")
            print(f"Patched script: {cs_file}")


def remove_windows_only_native_plugins(assets_dir: Path) -> None:
    plugins_dir = assets_dir / "Plugins"
    if not plugins_dir.exists():
        return

    for dll_name in ("RFLib_CNative_2018.dll", "lib_burst_generated.dll"):
        for dll_path in plugins_dir.rglob(dll_name):
            dll_path.unlink()
            meta = dll_path.with_name(dll_path.name + ".meta")
            if meta.exists():
                meta.unlink()
            print(f"Removed Windows-only native plugin: {dll_path}")


def remove_duplicate_unity_plugins(assets_dir: Path) -> None:
    plugins_dir = assets_dir / "Plugins"
    if not plugins_dir.exists():
        return

    duplicate_prefixes = (
        "Unity.",
        "UnityEngine.",
        "Autodesk.Fbx",
        "Newtonsoft.Json.dll",
        "System.",
        "Mono.",
        "mscorlib.dll",
        "netstandard.dll",
    )
    removed = 0
    for dll_path in list(plugins_dir.rglob("*.dll")):
        name = dll_path.name
        if name.startswith(duplicate_prefixes):
            dll_path.unlink()
            meta = dll_path.with_name(name + ".meta")
            if meta.exists():
                meta.unlink()
            removed += 1
    print(f"Removed {removed} duplicate Unity/framework DLLs from Assets/Plugins (supplied by UPM/Editor)")


def remove_dummy_liltoon_shaders(assets_dir: Path) -> None:
    shader_dir = assets_dir / "Shader"
    if not shader_dir.exists():
        return
    for shader in shader_dir.glob("*lilToon*.shader"):
        content = shader.read_text(encoding="utf-8", errors="replace")
        if "DummyShaderTextExporter" in content:
            shader.unlink()
            meta = shader.with_name(shader.name + ".meta")
            if meta.exists():
                meta.unlink()
            print(f"Removed dummy lilToon shader stub (replaced by package): {shader.name}")


def merge_manifest(project_root: Path) -> None:
    manifest_path = project_root / "Packages" / "manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    if manifest_path.exists():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        data = {"dependencies": {}}
    deps = data.setdefault("dependencies", {})
    for pkg, ver in REQUIRED_PACKAGES.items():
        deps.setdefault(pkg, ver)
    for pkg, ver in FORCE_UPGRADE_PACKAGES.items():
        deps[pkg] = ver
    manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"Updated Packages/manifest.json ({len(deps)} dependencies)")
    print(json.dumps(data, indent=2))


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: prepare_unity_project.py <unity-project-root>", file=sys.stderr)
        return 2
    project_root = Path(sys.argv[1]).resolve()
    assets_dir = project_root / "Assets"
    if not assets_dir.is_dir():
        print(f"Assets directory missing under {project_root}", file=sys.stderr)
        return 1

    patch_scripts(assets_dir)
    remove_windows_only_native_plugins(assets_dir)
    remove_duplicate_unity_plugins(assets_dir)
    remove_dummy_liltoon_shaders(assets_dir)
    merge_manifest(project_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
