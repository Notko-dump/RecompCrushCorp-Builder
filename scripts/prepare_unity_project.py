#!/usr/bin/env python3
"""Post-processes an AssetRipper-exported Unity project for Linux64 / Android builds."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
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
    "BootLoadingScreen.cs": """using System.Threading.Tasks;
using Unity.Entities;
using Unity.Scenes;
using UnityEngine;

namespace PerfectOrder.UI
{
public class BootLoadingScreen : MonoBehaviour
{
\t[SerializeField]
\tprivate SubScene[] subScenes;

\t[SerializeField]
\tprivate LoadingScreen loadingScreen;

\tprivate async void Start()
\t{
\t\tif (loadingScreen != null)
\t\t{
\t\t\tloadingScreen.StartLoad();
\t\t}
\t\tawait WaitUntilAllSubScenesLoaded();
\t\tDebug.Log("All subscenes loaded!");
\t\tif (loadingScreen != null)
\t\t{
\t\t\tloadingScreen.EndLoad();
\t\t}
\t}

\tprivate async Task WaitUntilAllSubScenesLoaded()
\t{
\t\tfloat startTime = Time.realtimeSinceStartup;
\t\tWorld defaultWorld = World.DefaultGameObjectInjectionWorld;
\t\tif (defaultWorld == null || subScenes == null || subScenes.Length == 0)
\t\t{
\t\t\tawait Task.Yield();
\t\t\treturn;
\t\t}
\t\tWorldUnmanaged world = defaultWorld.Unmanaged;
\t\twhile (Time.realtimeSinceStartup - startTime < 2.0f)
\t\t{
\t\t\tbool allLoaded = true;
\t\t\tforeach (SubScene subScene in subScenes)
\t\t\t{
\t\t\t\tif (subScene == null ||
\t\t\t\t    !subScene.isActiveAndEnabled ||
\t\t\t\t    subScene.SceneGUID.Equals(default(Unity.Entities.Hash128)))
\t\t\t\t{
\t\t\t\t\tcontinue;
\t\t\t\t}
\t\t\t\tEntity sceneEntity = SceneSystem.GetSceneEntity(world, subScene.SceneGUID);
\t\t\t\tif (sceneEntity == Entity.Null || !SceneSystem.IsSceneLoaded(world, sceneEntity))
\t\t\t\t{
\t\t\t\t\tallLoaded = false;
\t\t\t\t\tbreak;
\t\t\t\t}
\t\t\t}
\t\t\tif (allLoaded)
\t\t\t{
\t\t\t\tbreak;
\t\t\t}
\t\t\tawait Task.Yield();
\t\t}
\t}
}
}
""",
}


SIMPLE_SKYBOX_SHADER = """Shader "OccaSoftware/SuperSimpleSkybox"
{
\tProperties
\t{
\t\t_SkyColor ("Sky Color", Color) = (0.28, 0.55, 0.90, 1)
\t\t_HorizonColor ("Horizon Color", Color) = (0.72, 0.86, 0.98, 1)
\t\t_GroundColor ("Ground Color", Color) = (0.22, 0.25, 0.28, 1)
\t\t_SunColor ("Sun Color", Color) = (1.0, 0.96, 0.85, 1)
\t}
\tSubShader
\t{
\t\tTags { "Queue"="Background" "RenderType"="Background" "PreviewType"="Skybox" }
\t\tCull Off
\t\tZWrite Off
\t\tPass
\t\t{
\t\t\tCGPROGRAM
\t\t\t#pragma vertex vert
\t\t\t#pragma fragment frag
\t\t\t#include "UnityCG.cginc"

\t\t\tfixed4 _SkyColor;
\t\t\tfixed4 _HorizonColor;
\t\t\tfixed4 _GroundColor;
\t\t\tfixed4 _SunColor;

\t\t\tstruct appdata { float4 vertex : POSITION; };
\t\t\tstruct v2f { float4 pos : SV_POSITION; float3 dir : TEXCOORD0; };

\t\t\tv2f vert(appdata v)
\t\t\t{
\t\t\t\tv2f o;
\t\t\t\to.pos = UnityObjectToClipPos(v.vertex);
\t\t\t\to.dir = v.vertex.xyz;
\t\t\t\treturn o;
\t\t\t}

\t\t\tfixed4 frag(v2f i) : SV_Target
\t\t\t{
\t\t\t\tfloat3 d = normalize(i.dir);
\t\t\t\tfloat h = d.y;
\t\t\t\tfixed3 col = h >= 0.0
\t\t\t\t\t? lerp(_HorizonColor.rgb, _SkyColor.rgb, pow(saturate(h), 0.55))
\t\t\t\t\t: lerp(_HorizonColor.rgb, _GroundColor.rgb, pow(saturate(-h), 0.55));
\t\t\t\tfloat sunAmt = pow(saturate(dot(d, normalize(_WorldSpaceLightPos0.xyz))), 96.0);
\t\t\t\tcol += _SunColor.rgb * sunAmt * 0.6;
\t\t\t\treturn fixed4(col, 1.0);
\t\t\t}
\t\t\tENDCG
\t\t}
\t}
}
"""

PACKAGE_DUMMY_SHADER_PREFIXES = (
    "lilToon",
    "Hidden/lilToon",
    "Hidden/ltspass_",
    "_lil/",
    "TextMeshPro/",
    "Hidden/ProBuilder/",
    "Universal Render Pipeline/",
    "Hidden/Universal Render Pipeline/",
    "Hidden/Universal/",
    "Hidden/Core/",
    "Hidden/CoreSRP/",
    "TerrainEngine/",
    "Hidden/TerrainEngine/",
    "Sprites/",
    "UI/",
    "Skybox/",
    "Hidden/Shader Graphs/",
)

SHADER_NAME_RE = re.compile(r'^\s*Shader\s+"([^"]+)"', re.MULTILINE)
META_GUID_RE = re.compile(r"^guid:\s*([0-9a-fA-F]{32})\s*$", re.MULTILINE)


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
        elif cs_file.name == "UserDataManager.cs":
            updated = re.sub(
                r"(public void ChangeResolution\(int width, int height\)\s*\{)",
                r"\1\n\t\t\t\tif (width < 640 || height < 480)\n\t\t\t\t{\n\t\t\t\t\twidth = Screen.currentResolution.width >= 640 ? Screen.currentResolution.width : 1280;\n\t\t\t\t\theight = Screen.currentResolution.height >= 480 ? Screen.currentResolution.height : 720;\n\t\t\t\t}",
                updated,
            )
            updated = updated.replace(
                "ChangeResolution(Display.main.systemWidth, Display.main.systemHeight);",
                "ChangeResolution(Screen.width >= 640 ? Screen.width : Display.main.systemWidth, Screen.height >= 480 ? Screen.height : Display.main.systemHeight);",
            )
            updated = re.sub(
                r"(public void SetPostProcessingVolume\(Volume volume\)\s*\{)",
                r"\1\n\t\t\t\tif (volume == null || volume.profile == null)\n\t\t\t\t{\n\t\t\t\t\treturn;\n\t\t\t\t}",
                updated,
            )
        elif cs_file.name == "PostProcessingVolume.cs":
            updated = updated.replace(
                "Volume component = GetComponent<Volume>();",
                "Volume component = GetComponent<Volume>();\n\t\t\t\tif (component == null) { yield break; }",
            )
        elif cs_file.name == "GameManager.cs":
            updated = updated.replace(
                'int num = Application.version.LastIndexOf("_v");',
                'int num = Application.version.LastIndexOf("_v");\n\t\t\t\tif (num < 0)\n\t\t\t\t{\n\t\t\t\t\tnumberText.text = string.IsNullOrEmpty(Application.version) ? "v0.2.1e" : Application.version;\n\t\t\t\t\tbuildDesignation.text = "Alpha";\n\t\t\t\t\tInitializeUniqueUserGUID();\n\t\t\t\t\treturn;\n\t\t\t\t}',
            )
            updated = updated.replace(
                "userGUID.gameObject.SetActive(value: false);",
                "if ((bool)userGUID) { userGUID.gameObject.SetActive(value: false); }",
            )
        elif cs_file.name == "ConsoleMain.cs":
            updated = re.sub(
                r"bool flag = \(imageDisplay\.enabled = false\);\s*bool enabled = \(rawImage\.enabled = flag\);\s*image\.enabled = enabled;\s*maskRevealedPosition = signalImageMask\.rectTransform\.anchoredPosition;",
                "if ((bool)imageDisplay) imageDisplay.enabled = false;\n\t\t\tif ((bool)rawImage) rawImage.enabled = false;\n\t\t\tif ((bool)image) image.enabled = false;\n\t\t\tif ((bool)signalImageMask) maskRevealedPosition = signalImageMask.rectTransform.anchoredPosition;",
                updated,
            )
        elif cs_file.name == "GiantessGaze.cs":
            updated = re.sub(
                r"(private void StoreShapeKeyIndices\(\)\s*\{)",
                r"\1\n\t\t\tif (headMesh == null || eyesClosedShapeKeys == null) { return; }",
                updated,
            )
        elif cs_file.name == "ProximityDialogue.cs":
            updated = re.sub(
                r"(private void FindYapShapeKeys\(\)\s*\{)",
                r"\1\n\t\t\tif (!faceRend || !faceRend.sharedMesh) { return; }",
                updated,
            )
        elif cs_file.name == "RASCALSkinnedMeshCollider.cs":
            updated = re.sub(
                r"(internal IEnumerable<bool> ProcessWeights\(\)\s*\{)",
                r"\1\n\t\t\tif (!skinnedMesh || !skinnedMesh.sharedMesh || !skinnedMesh.sharedMesh.isReadable) { yield break; }",
                updated,
            )
        elif cs_file.name == "PlayerManager.cs":
            updated = updated.replace(
                'playerSpawn = GameObject.Find("PlayerSpawn");',
                'playerSpawn = GameObject.Find("PlayerSpawn") ?? new GameObject("PlayerSpawn");',
            )
        elif cs_file.name == "JsonDataService.cs":
            updated = updated.replace(
                "File.WriteAllText(text, JsonConvert.SerializeObject(text, Formatting.Indented));",
                "File.WriteAllText(text, JsonConvert.SerializeObject(data, Formatting.Indented, jsonSerializerSettings));",
            )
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


def process_dummy_shaders(project_root: Path, assets_dir: Path) -> None:
    shader_dir = assets_dir / "Shader"
    if not shader_dir.exists():
        return
    removed = 0
    replaced_skybox = 0
    dummy_map: dict[str, str] = {}

    for shader in list(shader_dir.rglob("*.shader")):
        content = shader.read_text(encoding="utf-8", errors="replace")
        if "DummyShaderTextExporter" not in content:
            continue

        name_match = SHADER_NAME_RE.search(content)
        shader_name = name_match.group(1) if name_match else shader.stem
        meta = shader.with_name(shader.name + ".meta")
        if meta.exists():
            guid_match = META_GUID_RE.search(meta.read_text(encoding="utf-8", errors="replace"))
            if guid_match:
                dummy_map[guid_match.group(1).lower()] = shader_name

        if shader_name == "OccaSoftware/SuperSimpleSkybox":
            shader.write_text(SIMPLE_SKYBOX_SHADER, encoding="utf-8")
            replaced_skybox += 1
            continue

        if shader_name.startswith(PACKAGE_DUMMY_SHADER_PREFIXES):
            shader.unlink()
            if meta.exists():
                meta.unlink()
            removed += 1

    map_path = project_root / "CrushDummyShaderMap.json"
    map_path.write_text(json.dumps(dummy_map, indent=2) + "\n", encoding="utf-8")
    print(
        f"Processed {len(dummy_map)} dummy shaders: removed {removed} package stubs, "
        f"replaced {replaced_skybox} skybox shaders, wrote {map_path.name}"
    )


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


RUNTIME_INPUT_BOOTSTRAP_CS = """using System;
using System.Collections;
using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem;
using UnityEngine.InputSystem.UI;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RecompCrushCorp.Runtime
{
\tpublic sealed class CrushRuntimeInputBootstrap : MonoBehaviour
\t{
\t\tprivate static CrushRuntimeInputBootstrap _instance;
\t\tprivate readonly List<Camera> _throttledPreviewCameras = new List<Camera>();
\t\tprivate int _previewFrameCounter;

\t\t[RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.AfterSceneLoad)]
\t\tprivate static void Install()
\t\t{
\t\t\tif (_instance != null)
\t\t\t{
\t\t\t\treturn;
\t\t\t}

\t\t\tvar host = new GameObject("CrushRuntimeInputBootstrap");
\t\t\tDontDestroyOnLoad(host);
\t\t\t_instance = host.AddComponent<CrushRuntimeInputBootstrap>();
\t\t\tSceneManager.sceneLoaded += _instance.OnSceneLoaded;
\t\t\t_instance.ApplyGlobalPerformanceDefaults();
\t\t\t_instance.ApplyFixes(SceneManager.GetActiveScene());
\t\t}

\t\tprivate void OnDestroy()
\t\t{
\t\t\tif (_instance == this)
\t\t\t{
\t\t\t\tSceneManager.sceneLoaded -= OnSceneLoaded;
\t\t\t\t_instance = null;
\t\t\t}
\t\t}

\t\tprivate void OnApplicationFocus(bool hasFocus)
\t\t{
\t\t\tif (!hasFocus)
\t\t\t{
\t\t\t\treturn;
\t\t\t}

\t\t\tstring sceneName = SceneManager.GetActiveScene().name;
\t\t\tif (sceneName == "Title" || sceneName == "Boot")
\t\t\t{
\t\t\t\tCursor.lockState = CursorLockMode.None;
\t\t\t\tCursor.visible = true;
\t\t\t}
\t\t}

\t\tprivate void LateUpdate()
\t\t{
\t\t\tif (_throttledPreviewCameras.Count == 0)
\t\t\t{
\t\t\t\treturn;
\t\t\t}

\t\t\t_previewFrameCounter++;
\t\t\tif (_previewFrameCounter % 5 != 0)
\t\t\t{
\t\t\t\treturn;
\t\t\t}

\t\t\tfor (int i = _throttledPreviewCameras.Count - 1; i >= 0; i--)
\t\t\t{
\t\t\t\tCamera cam = _throttledPreviewCameras[i];
\t\t\t\tif (cam == null)
\t\t\t\t{
\t\t\t\t\t_throttledPreviewCameras.RemoveAt(i);
\t\t\t\t\tcontinue;
\t\t\t\t}

\t\t\t\tif (cam.gameObject.activeInHierarchy && !cam.enabled && cam.targetTexture != null)
\t\t\t\t{
\t\t\t\t\tcam.Render();
\t\t\t\t}
\t\t\t}
\t\t}

\t\tprivate void ApplyGlobalPerformanceDefaults()
\t\t{
\t\t\tQualitySettings.vSyncCount = 0;
\t\t\tApplication.targetFrameRate = 60;
\t\t\tQualitySettings.lodBias = 1.0f;
\t\t\tQualitySettings.anisotropicFiltering = AnisotropicFiltering.Enable;
\t\t\tQualitySettings.softParticles = false;
\t\t\tQualitySettings.realtimeReflectionProbes = false;
\t\t\tPhysics.defaultSolverIterations = 4;
\t\t\tPhysics.defaultSolverVelocityIterations = 1;
\t\t\tTime.maximumDeltaTime = 0.1f;
\t\t}

\t\tprivate void OnSceneLoaded(Scene scene, LoadSceneMode mode)
\t\t{
\t\t\tApplyGlobalPerformanceDefaults();
\t\t\tApplyScenePerformanceOptimization(scene);
\t\t\tApplyFixes(scene);
\t\t\tStartCoroutine(DelayedSceneCheck(scene));
\t\t}

\t\tprivate IEnumerator DelayedSceneCheck(Scene scene)
\t\t{
\t\t\tyield return new WaitForSecondsRealtime(0.5f);
\t\t\tApplyScenePerformanceOptimization(scene);
\t\t\tApplyFixes(scene);
\t\t\tyield return new WaitForSecondsRealtime(2.5f);
\t\t\tApplyFixes(scene);
\t\t\tif (scene.name == "Title")
\t\t\t{
\t\t\t\tLogTitleUiDiagnostics();
\t\t\t}
\t\t}

\t\tprivate void ApplyScenePerformanceOptimization(Scene scene)
\t\t{
\t\t\t_throttledPreviewCameras.Clear();

\t\t\tforeach (Camera cam in FindObjectsByType<Camera>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (cam.farClipPlane > 50000f)
\t\t\t\t{
\t\t\t\t\tcam.farClipPlane = 50000f;
\t\t\t\t}

\t\t\t\tif (cam.targetTexture != null)
\t\t\t\t{
\t\t\t\t\tcam.allowMSAA = false;
\t\t\t\t\tcam.allowHDR = false;
\t\t\t\t\tRenderTexture rt = cam.targetTexture;
\t\t\t\t\tif (rt.width > 512 || rt.height > 512)
\t\t\t\t\t{
\t\t\t\t\t\trt.Release();
\t\t\t\t\t\trt.width = Mathf.Min(rt.width, 512);
\t\t\t\t\t\trt.height = Mathf.Min(rt.height, 512);
\t\t\t\t\t\trt.antiAliasing = 1;
\t\t\t\t\t\trt.Create();
\t\t\t\t\t}

\t\t\t\t\tif (cam.name.IndexOf("Preview", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t    rt.name.IndexOf("Preview", StringComparison.OrdinalIgnoreCase) >= 0)
\t\t\t\t\t{
\t\t\t\t\t\tcam.enabled = false;
\t\t\t\t\t\t_throttledPreviewCameras.Add(cam);
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}

\t\t\tint disabledLightShadows = 0;
\t\t\tforeach (Light lightComp in FindObjectsByType<Light>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (lightComp.type != LightType.Directional && lightComp.shadows != LightShadows.None)
\t\t\t\t{
\t\t\t\t\tlightComp.shadows = LightShadows.None;
\t\t\t\t\tdisabledLightShadows++;
\t\t\t\t}
\t\t\t}

\t\t\tint culledShadowCasters = 0;
\t\t\tforeach (MeshRenderer mr in FindObjectsByType<MeshRenderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (mr.shadowCastingMode != ShadowCastingMode.Off && mr.bounds.size.sqrMagnitude < 1.2f)
\t\t\t\t{
\t\t\t\t\tmr.shadowCastingMode = ShadowCastingMode.Off;
\t\t\t\t\tculledShadowCasters++;
\t\t\t\t}
\t\t\t}

\t\t\tint disabledVfx = 0;
\t\t\tType vfxType = Type.GetType("UnityEngine.VFX.VisualEffect, UnityEngine.VFXModule");
\t\t\tif (vfxType != null)
\t\t\t{
\t\t\t\tforeach (UnityEngine.Object obj in FindObjectsByType(vfxType, FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t\t{
\t\t\t\t\tif (obj is Behaviour behaviour && behaviour.enabled)
\t\t\t\t\t{
\t\t\t\t\t\tbehaviour.enabled = false;
\t\t\t\t\t\tdisabledVfx++;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}

\t\t\tif (disabledLightShadows > 0 || culledShadowCasters > 0 || disabledVfx > 0 || _throttledPreviewCameras.Count > 0)
\t\t\t{
\t\t\t\tDebug.Log("[RecompCrushCorp] Optimized scene " + scene.name +
\t\t\t\t          ": lightShadowsDisabled=" + disabledLightShadows +
\t\t\t\t          ", smallShadowCastersCulled=" + culledShadowCasters +
\t\t\t\t          ", brokenVfxDisabled=" + disabledVfx +
\t\t\t\t          ", throttledPreviewCams=" + _throttledPreviewCameras.Count);
\t\t\t}
\t\t}

\t\tprivate void ApplyFixes(Scene scene)
\t\t{
\t\t\tif (scene.name == "Title" || scene.name == "Boot")
\t\t\t{
\t\t\t\tCursor.lockState = CursorLockMode.None;
\t\t\t\tCursor.visible = true;
\t\t\t}

\t\t\tEventSystem[] eventSystems = FindObjectsByType<EventSystem>(FindObjectsInactive.Include, FindObjectsSortMode.None);
\t\t\tEventSystem activeEs = EventSystem.current;
\t\t\tif (activeEs == null && eventSystems.Length > 0)
\t\t\t{
\t\t\t\tactiveEs = eventSystems[0];
\t\t\t\tif (!activeEs.gameObject.activeSelf)
\t\t\t\t{
\t\t\t\t\tactiveEs.gameObject.SetActive(true);
\t\t\t\t}
\t\t\t\tactiveEs.enabled = true;
\t\t\t}

\t\t\tif (activeEs == null)
\t\t\t{
\t\t\t\tvar esObj = new GameObject("RecompEventSystem");
\t\t\t\tactiveEs = esObj.AddComponent<EventSystem>();
\t\t\t}

\t\t\tbool hasNewInputDevices = InputSystem.devices.Count > 0;
\t\t\tforeach (BaseInputModule mod in activeEs.GetComponents<BaseInputModule>())
\t\t\t{
\t\t\t\tif (mod.GetType().Name == "XRUIInputModule")
\t\t\t\t{
\t\t\t\t\tmod.enabled = false;
\t\t\t\t}
\t\t\t\telse if (mod is StandaloneInputModule)
\t\t\t\t{
\t\t\t\t\tmod.enabled = !hasNewInputDevices;
\t\t\t\t}
\t\t\t}

\t\t\tInputSystemUIInputModule uiMod = activeEs.GetComponent<InputSystemUIInputModule>();
\t\t\tif (uiMod == null)
\t\t\t{
\t\t\t\tuiMod = activeEs.gameObject.AddComponent<InputSystemUIInputModule>();
\t\t\t}

\t\t\tif (hasNewInputDevices)
\t\t\t{
\t\t\t\tbool missingActions = uiMod.actionsAsset == null ||
\t\t\t\t                      uiMod.point == null || uiMod.point.action == null || uiMod.point.action.bindings.Count == 0 ||
\t\t\t\t                      uiMod.leftClick == null || uiMod.leftClick.action == null || uiMod.leftClick.action.bindings.Count == 0 ||
\t\t\t\t                      uiMod.submit == null || uiMod.submit.action == null || uiMod.submit.action.bindings.Count == 0;
\t\t\t\tif (missingActions)
\t\t\t\t{
\t\t\t\t\tuiMod.actionsAsset = null;
\t\t\t\t\tuiMod.AssignDefaultActions();
\t\t\t\t\tDebug.Log("[RecompCrushCorp] Assigned default UI input actions on " + activeEs.name);
\t\t\t\t}

\t\t\t\tif (uiMod.actionsAsset != null)
\t\t\t\t{
\t\t\t\t\tuiMod.actionsAsset.Enable();
\t\t\t\t}
\t\t\t\tuiMod.enabled = false;
\t\t\t\tuiMod.enabled = true;
\t\t\t}
\t\t\telse
\t\t\t{
\t\t\t\tuiMod.enabled = false;
\t\t\t\tStandaloneInputModule legacyMod = activeEs.GetComponent<StandaloneInputModule>();
\t\t\t\tif (legacyMod == null)
\t\t\t\t{
\t\t\t\t\tlegacyMod = activeEs.gameObject.AddComponent<StandaloneInputModule>();
\t\t\t\t}
\t\t\t\tlegacyMod.enabled = true;
\t\t\t\tDebug.LogWarning("[RecompCrushCorp] No InputSystem devices detected; enabled StandaloneInputModule fallback.");
\t\t\t}

\t\t\tforeach (Canvas canvas in FindObjectsByType<Canvas>(FindObjectsInactive.Include, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif ((canvas.renderMode == RenderMode.ScreenSpaceOverlay || canvas.renderMode == RenderMode.ScreenSpaceCamera) &&
\t\t\t\t    canvas.GetComponent<GraphicRaycaster>() == null)
\t\t\t\t{
\t\t\t\t\tcanvas.gameObject.AddComponent<GraphicRaycaster>();
\t\t\t\t\tDebug.Log("[RecompCrushCorp] Added GraphicRaycaster to canvas " + canvas.name);
\t\t\t\t}
\t\t\t}

\t\t\tforeach (CanvasGroup cg in FindObjectsByType<CanvasGroup>(FindObjectsInactive.Include, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (cg.alpha <= 0.05f && cg.blocksRaycasts &&
\t\t\t\t    (cg.name.IndexOf("Loading", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t     cg.name.IndexOf("Fade", StringComparison.OrdinalIgnoreCase) >= 0))
\t\t\t\t{
\t\t\t\t\tcg.blocksRaycasts = false;
\t\t\t\t\tcg.interactable = false;
\t\t\t\t}
\t\t\t}

\t\t\tif (scene.name == "Title")
\t\t\t{
\t\t\t\tGameObject currentSel = activeEs.currentSelectedGameObject;
\t\t\t\tbool badSelection = currentSel == null || currentSel.GetComponent<Button>() == null;
\t\t\t\tif (badSelection)
\t\t\t\t{
\t\t\t\t\tButton preferred = null;
\t\t\t\t\tforeach (Button btn in FindObjectsByType<Button>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t\t\t{
\t\t\t\t\t\tif (!btn.IsInteractable() || !btn.gameObject.activeInHierarchy)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tcontinue;
\t\t\t\t\t\t}
\t\t\t\t\t\tif (btn.name.IndexOf("NewGame", StringComparison.OrdinalIgnoreCase) >= 0)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tpreferred = btn;
\t\t\t\t\t\t\tbreak;
\t\t\t\t\t\t}
\t\t\t\t\t\tif (preferred == null)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tpreferred = btn;
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t\tif (preferred != null)
\t\t\t\t\t{
\t\t\t\t\t\tactiveEs.SetSelectedGameObject(preferred.gameObject);
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}

\t\tprivate void LogTitleUiDiagnostics()
\t\t{
\t\t\tEventSystem es = EventSystem.current;
\t\t\tInputSystemUIInputModule ui = es != null ? es.GetComponent<InputSystemUIInputModule>() : null;
\t\t\tbool pointOk = ui != null && ui.point != null && ui.point.action != null && ui.point.action.enabled;
\t\t\tbool clickOk = ui != null && ui.leftClick != null && ui.leftClick.action != null && ui.leftClick.action.enabled;
\t\t\tint pointControls = (ui != null && ui.point != null && ui.point.action != null) ? ui.point.action.controls.Count : 0;
\t\t\tint clickControls = (ui != null && ui.leftClick != null && ui.leftClick.action != null) ? ui.leftClick.action.controls.Count : 0;
\t\t\tvar devNames = new List<string>();
\t\t\tforeach (InputDevice d in InputSystem.devices)
\t\t\t{
\t\t\t\tdevNames.Add(d.layout + ":" + d.name);
\t\t\t}
\t\t\tDebug.Log(
\t\t\t\t"[RecompCrushCorp] UI Ready Check: es=" + (es != null ? es.name : "null") +
\t\t\t\t", module=" + (es != null && es.currentInputModule != null ? es.currentInputModule.GetType().Name : "null") +
\t\t\t\t", devices=" + InputSystem.devices.Count + "[" + string.Join(",", devNames) + "]" +
\t\t\t\t", mousePresent=" + (Mouse.current != null) +
\t\t\t\t", keyboardPresent=" + (Keyboard.current != null) +
\t\t\t\t", pointOk=" + pointOk + "(ctrl=" + pointControls + ")" +
\t\t\t\t", clickOk=" + clickOk + "(ctrl=" + clickControls + ")" +
\t\t\t\t", selected=" + (es != null && es.currentSelectedGameObject != null ? es.currentSelectedGameObject.name : "null") +
\t\t\t\t", lock=" + Cursor.lockState +
\t\t\t\t", visible=" + Cursor.visible +
\t\t\t\t", quality=" + QualitySettings.GetQualityLevel());
\t\t}
\t}
}
"""


def write_runtime_input_bootstrap(assets_dir: Path) -> None:
    target = assets_dir / "Scripts" / "CrushRuntimeInputBootstrap.cs"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(RUNTIME_INPUT_BOOTSTRAP_CS, encoding="utf-8")
    print(f"Wrote runtime UI input bootstrap: {target}")


def _set_or_insert_player_setting(content: str, key: str, value: str) -> str:
    pattern = re.compile(rf"^([ \t]*{re.escape(key)}:[ \t]*).*$", re.MULTILINE)
    if pattern.search(content):
        return pattern.sub(rf"\g<1>{value}", content, count=1)
    header = re.search(r"^PlayerSettings:\s*\r?\n", content, re.MULTILINE)
    if header:
        insert_pos = header.end()
        return content[:insert_pos] + f"  {key}: {value}\n" + content[insert_pos:]
    return content + f"\n  {key}: {value}\n"


def enable_unsafe_compilation(project_root: Path, assets_dir: Path) -> None:
    (assets_dir / "csc.rsp").write_text("-unsafe\n", encoding="utf-8")
    ps_path = project_root / "ProjectSettings" / "ProjectSettings.asset"
    if ps_path.exists():
        content = ps_path.read_text(encoding="utf-8", errors="replace")
        updated = _set_or_insert_player_setting(content, "allowUnsafeCode", "1")
        updated = _set_or_insert_player_setting(updated, "activeInputHandler", "2")
        updated = _set_or_insert_player_setting(updated, "enableNativePlatformBackendsForNewInputSystem", "1")
        updated = _set_or_insert_player_setting(updated, "disableOldInputManagerSupport", "0")
        if updated != content:
            ps_path.write_text(updated, encoding="utf-8")
            print(
                "Patched ProjectSettings.asset: allowUnsafeCode=1, activeInputHandler=2, "
                "enableNativePlatformBackendsForNewInputSystem=1, disableOldInputManagerSupport=0"
            )
        else:
            print("ProjectSettings.asset already had allowUnsafeCode=1 and activeInputHandler=2")
    print("Configured Assets/csc.rsp with -unsafe")


def transcode_videos_to_webm(assets_dir: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("Warning: ffmpeg not found; skipping .mp4/.m4v -> .webm transcoding")
        return

    converted = 0
    failed = 0
    candidates = [
        p for p in sorted(assets_dir.rglob("*"))
        if p.is_file() and p.suffix.lower() in (".mp4", ".m4v")
    ]
    for src in candidates:
        dst = src.with_suffix(".webm")
        src_meta = src.with_name(src.name + ".meta")
        dst_meta = dst.with_name(dst.name + ".meta")
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(src),
                "-c:v",
                "libvpx",
                "-crf",
                "24",
                "-b:v",
                "1M",
                "-c:a",
                "libvorbis",
                "-q:a",
                "4",
                str(dst),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
            src.unlink()
            if src_meta.exists():
                if dst_meta.exists():
                    dst_meta.unlink()
                src_meta.rename(dst_meta)
            converted += 1
        else:
            if dst.exists():
                dst.unlink()
            failed += 1
            print(f"Warning: failed to transcode {src.name} to webm: {proc.stderr.strip()}")

    if candidates:
        print(f"Transcoded video clips to Linux/Android-compatible WebM (VP8/Vorbis): converted={converted}, failed={failed}")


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
    write_runtime_input_bootstrap(assets_dir)
    remove_windows_only_native_plugins(assets_dir)
    export_note = project_root / "CrushPluginScriptMap.json"
    if not export_note.exists():
        print("Warning: CrushPluginScriptMap.json not found before removing duplicate Unity DLLs")
    remove_duplicate_unity_plugins(assets_dir)
    process_dummy_shaders(project_root, assets_dir)
    transcode_videos_to_webm(assets_dir)
    enable_unsafe_compilation(project_root, assets_dir)
    merge_manifest(project_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
