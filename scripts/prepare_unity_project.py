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


DOTS_SYSTEM_OVERRIDES = {
    "BallSystem.cs": """using Unity.Entities;
using Unity.Transforms;

public partial struct BallSystem : ISystem
{
\tpublic partial struct BallJob : IJobEntity
\t{
\t\tpublic float deltaTime;

\t\tpublic void Execute(ref BallData ball, ref LocalTransform transform)
\t\t{
\t\t\ttransform = transform.Translate(ball.speed * deltaTime * ball.direction);
\t\t}
\t}

\tpublic void OnCreate(ref SystemState state)
\t{
\t\tstate.RequireForUpdate<BallData>();
\t}

\tpublic void OnUpdate(ref SystemState state)
\t{
\t\tstate.Dependency = new BallJob
\t\t{
\t\t\tdeltaTime = state.WorldUnmanaged.Time.DeltaTime
\t\t}.ScheduleParallel(state.Dependency);
\t}
}
""",
    "BuildingSystemInitializer.cs": """using System.Collections.Generic;
using System.Runtime.InteropServices;
using PerfectOrder.Destruction;
using Unity.Burst;
using Unity.Collections;
using Unity.Entities;
using Unity.Transforms;
using UnityEngine;

namespace PerfectOrder.City
{
[BurstCompile]
public partial struct BuildingSystemInitializer : ISystem
{
\tpublic partial struct InitializeJob : IJobEntity
\t{
\t\tpublic EntityCommandBuffer ecb;

\t\tpublic void Execute(BuildingInitializeTag _, ref BuildingData data, ref BuildingLightingData lighting, ref DynamicBuffer<Child> group, ref DynamicBuffer<BuildingEmissiveColor> colors)
\t\t{
\t\t\tNativeArray<Child> array = group.ToNativeArray(Allocator.Temp);
\t\t\tarray.Sort<Child, IndexComparer>(default);
\t\t\tfor (int i = 0; i < array.Length; i++)
\t\t\t{
\t\t\t\tChild child = array[i];
\t\t\t\tBuildingData component = new BuildingData
\t\t\t\t{
\t\t\t\t\tentity = data.entity,
\t\t\t\t\tID = data.ID,
\t\t\t\t\tisActive = data.isActive,
\t\t\t\t\tareLightsOn = data.areLightsOn,
\t\t\t\t\tlightsOnColor = data.lightsOnColor
\t\t\t\t};
\t\t\t\tBuildingLightingData component2 = new BuildingLightingData
\t\t\t\t{
\t\t\t\t\tvalue = lighting.value
\t\t\t\t};
\t\t\t\tif (i < colors.Length && !colors[i].color.Equals((Vector4)Color.black))
\t\t\t\t{
\t\t\t\t\tcomponent.lightsOnColor = (component2.value = colors[i].color);
\t\t\t\t\tecb.AddComponent<BuildingData>(child.Value);
\t\t\t\t\tecb.SetComponent(child.Value, component);
\t\t\t\t\tecb.AddComponent<BuildingLightingData>(child.Value);
\t\t\t\t\tecb.SetComponent(child.Value, component2);
\t\t\t\t}
\t\t\t}
\t\t\tcolors.Clear();
\t\t\tecb.RemoveComponent<BuildingInitializeTag>(data.entity);
\t\t\tarray.Dispose();
\t\t}
\t}

\t[StructLayout(LayoutKind.Sequential, Size = 1)]
\tpublic struct IndexComparer : IComparer<Child>
\t{
\t\tpublic int Compare(Child lhs, Child rhs)
\t\t{
\t\t\treturn lhs.Value.Index.CompareTo(rhs.Value.Index);
\t\t}
\t}

\tpublic void OnCreate(ref SystemState state)
\t{
\t\tstate.RequireForUpdate<BuildingInitializeTag>();
\t}

\t[BurstCompile]
\tpublic void OnUpdate(ref SystemState state)
\t{
\t\tEntityCommandBuffer ecb = new EntityCommandBuffer(Allocator.TempJob);
\t\tstate.Dependency = new InitializeJob
\t\t{
\t\t\tecb = ecb
\t\t}.Schedule(state.Dependency);
\t\tstate.Dependency.Complete();
\t\tecb.Playback(state.EntityManager);
\t\tecb.Dispose();
\t}
}
}
""",
    "BuildingSystem.cs": """using PerfectOrder.City;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Unity.Rendering;
using Unity.Transforms;
using UnityEngine;

namespace PerfectOrder.Destruction
{
public partial struct BuildingSystem : ISystem
{
\tpublic partial struct DisableJob : IJobEntity
\t{
\t\tpublic EntityCommandBuffer ecb;

\t\tpublic void Execute(ref BuildingData data, ref DynamicBuffer<Child> group)
\t\t{
\t\t\tif (!ECS_Data.Buildings.TryGetValue(data.ID, out var value))
\t\t\t{
\t\t\t\tECS_Data.CacheBakeBuilding(data.ID);
\t\t\t}
\t\t\telse if (data.isActive && value.isFlagged && ECS_Data.FlagBuilding(data.ID))
\t\t\t{
\t\t\t\tforeach (Child item in group)
\t\t\t\t{
\t\t\t\t\tecb.AddComponent<DisableRendering>(item.Value);
\t\t\t\t\tecb.SetEnabled(item.Value, value: false);
\t\t\t\t}
\t\t\t\tecb.AddComponent<DisableRendering>(data.entity);
\t\t\t\tecb.SetEnabled(data.entity, value: false);
\t\t\t\tdata.isActive = false;
\t\t\t}
\t\t}
\t}

\tpublic partial struct NoBufferDisableJob : IJobEntity
\t{
\t\tpublic EntityCommandBuffer ecb;

\t\tpublic void Execute(ref BuildingData data)
\t\t{
\t\t\tif (ECS_Data.Buildings.TryGetValue(data.ID, out var value) && data.isActive && value.isFlagged && ECS_Data.FlagBuilding(data.ID))
\t\t\t{
\t\t\t\tecb.AddComponent<DisableRendering>(data.entity);
\t\t\t\tecb.SetEnabled(data.entity, value: false);
\t\t\t\tdata.isActive = false;
\t\t\t}
\t\t}
\t}

\tpublic partial struct LightingJob : IJobEntity
\t{
\t\tpublic float4 onColor;
\t\tpublic float4 offColor;

\t\tpublic readonly void Execute(ref BuildingData data, ref BuildingLightingData lighting)
\t\t{
\t\t\tif (!ECS_Data.Buildings.TryGetValue(data.ID, out var value) || !data.isActive)
\t\t\t{
\t\t\t\treturn;
\t\t\t}
\t\t\tif (value.areLightsOn)
\t\t\t{
\t\t\t\tif (!data.areLightsOn)
\t\t\t\t{
\t\t\t\t\tlighting.value = data.lightsOnColor;
\t\t\t\t\tdata.areLightsOn = true;
\t\t\t\t}
\t\t\t}
\t\t\telse if (data.areLightsOn)
\t\t\t{
\t\t\t\tlighting.value = offColor;
\t\t\t\tdata.areLightsOn = false;
\t\t\t}
\t\t}
\t}

\tpublic void OnCreate(ref SystemState state, ref BuildingData data)
\t{
\t\tstate.RequireForUpdate<BuildingData>();
\t}

\tpublic void OnUpdate(ref SystemState state)
\t{
\t\tEntityCommandBuffer ecb = new EntityCommandBuffer(Allocator.TempJob);
\t\tstate.Dependency = new DisableJob { ecb = ecb }.Schedule(state.Dependency);
\t\tstate.Dependency = new NoBufferDisableJob { ecb = ecb }.Schedule(state.Dependency);
\t\tstate.Dependency = new LightingJob
\t\t{
\t\t\tonColor = (Vector4)Color.white,
\t\t\toffColor = (Vector4)Color.black
\t\t}.Schedule(state.Dependency);
\t\tstate.Dependency.Complete();
\t\tecb.Playback(state.EntityManager);
\t\tecb.Dispose();
\t}
}
}
""",
}


def patch_scripts(assets_dir: Path) -> None:
    for pattern in ("AssemblyTypeRegistry.cs*", "__JobReflectionRegistrationOutput__*.cs*", "__UnmanagedPostProcessorOutput__*.cs*"):
        for match in assets_dir.rglob(pattern):
            match.unlink()
            print(f"Removed DOTS codegen file: {match}")

    for cs_file in assets_dir.rglob("*.cs"):
        if cs_file.name in DOTS_SYSTEM_OVERRIDES:
            cs_file.write_text(DOTS_SYSTEM_OVERRIDES[cs_file.name], encoding="utf-8")
            print(f"Replaced DOTS system with sourcegen-clean implementation: {cs_file}")
            continue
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
    patterns = (
        "*lilToon*.shader",
        "TextMeshPro_*.shader",
        "Hidden_ProBuilder_*.shader",
        "Universal Render Pipeline_2D_Sprite-Lit-Default.shader",
    )
    removed = 0
    for pattern in patterns:
        for shader in shader_dir.glob(pattern):
            content = shader.read_text(encoding="utf-8", errors="replace")
            if "DummyShaderTextExporter" in content:
                shader.unlink()
                meta = shader.with_name(shader.name + ".meta")
                if meta.exists():
                    meta.unlink()
                removed += 1
    print(f"Removed {removed} dummy UPM shader stubs (replaced by packages)")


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


def enable_unsafe_compilation(project_root: Path, assets_dir: Path) -> None:
    (assets_dir / "csc.rsp").write_text("-unsafe\n", encoding="utf-8")
    ps_path = project_root / "ProjectSettings" / "ProjectSettings.asset"
    if ps_path.exists():
        content = ps_path.read_text(encoding="utf-8", errors="replace")
        updated = re.sub(r"(allowUnsafeCode:\s*)0", r"\g<1>1", content)
        if updated != content:
            ps_path.write_text(updated, encoding="utf-8")
            print("Enabled allowUnsafeCode in ProjectSettings.asset")
    print("Configured Assets/csc.rsp with -unsafe")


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
    enable_unsafe_compilation(project_root, assets_dir)
    merge_manifest(project_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
