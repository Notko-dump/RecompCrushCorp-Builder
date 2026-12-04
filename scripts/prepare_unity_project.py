#!/usr/bin/env python3
"""Post-processes an AssetRipper-exported Unity project for Linux64 / Android builds."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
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
    "jp.lilxyzw.liltoon": "https://github.com/lilxyzw/lilToon.git?path=Assets/lilToon#2.4.1",
}

FORCE_UPGRADE_PACKAGES = {
    "com.unity.burst": "1.8.31",
    "com.unity.collections": "2.7.1",
    "com.unity.entities": "1.5.0",
    "com.unity.entities.graphics": "1.5.0",
    "com.unity.physics": "1.5.0",
    "jp.lilxyzw.liltoon": "https://github.com/lilxyzw/lilToon.git?path=Assets/lilToon#2.4.1",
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


def _replace_brace_block(text: str, signature_pattern: str, replacement: str) -> str:
    match = re.search(signature_pattern, text)
    if not match:
        return text
    open_idx = text.find("{", match.start())
    if open_idx < 0:
        return text
    depth = 0
    in_string = False
    in_char = False
    escape = False
    end_idx = -1
    for i in range(open_idx, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and (in_string or in_char):
            escape = True
            continue
        if ch == '"' and not in_char:
            in_string = not in_string
            continue
        if ch == "'" and not in_string:
            in_char = not in_char
            continue
        if in_string or in_char:
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end_idx = i
                break
    if end_idx < 0:
        return text
    return text[: match.start()] + replacement + text[end_idx + 1 :]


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
            updated = updated.replace(
                'firstPersonViewRollEnabled = Convert.ToBoolean(PlayerPrefs.GetInt("FirstPersonHeadBobEnabled"));',
                'firstPersonViewRollEnabled = Convert.ToBoolean(PlayerPrefs.GetInt("FirstPersonViewRollEnabled"));',
            )
            updated = re.sub(
                r'(firstPersonViewRollEnabled\s*=\s*isEnabled;\s*PlayerPrefs\.SetInt\()"FirstPersonHeadBobEnabled"(,\s*Convert\.ToInt32\(isEnabled\)\);)',
                r'\1"FirstPersonViewRollEnabled"\2',
                updated,
            )
            updated = updated.replace(
                'path = "file://" + path;',
                'if (string.IsNullOrEmpty(path)) { yield break; }\n\t\tif (!File.Exists(path))\n\t\t{\n\t\t\tyield return new WaitForSecondsRealtime(0.25f);\n\t\t\tif (!File.Exists(path)) { yield break; }\n\t\t}\n\t\tpath = "file://" + path;',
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
            updated = re.sub(
                r"private void Start\(\)\s*\{\s*signalInterface\.console = this;\s*signalInterface\.Start\(\);\s*shopInterface\.console = this;\s*shopInterface\.Start\(\);\s*activeMenu = SignalMenu;\s*SignalMenu\.SetActive\(value: false\);\s*ShopMenu\.SetActive\(value: false\);\s*CommsMenu\.SetActive\(value: false\);\s*UpdateMenuState\(MenuState\.Signal\);\s*\}",
                "private void Start()\n\t{\n\t\tif (signalInterface != null) { signalInterface.console = this; signalInterface.Start(); }\n\t\tif (shopInterface != null) { shopInterface.console = this; shopInterface.Start(); }\n\t\tactiveMenu = SignalMenu;\n\t\tif ((bool)SignalMenu) SignalMenu.SetActive(value: false);\n\t\tif ((bool)ShopMenu) ShopMenu.SetActive(value: false);\n\t\tif ((bool)CommsMenu) CommsMenu.SetActive(value: false);\n\t\tUpdateMenuState(MenuState.Signal);\n\t}",
                updated,
            )
            updated = re.sub(
                r"(private void UpdateMenuState\(MenuState state\)\s*\{\s*if\s*\(activeMenu == ShopMenu\)\s*\{\s*)shopInterface\.ShopEnabled\(isEnabled: false\);(\s*\}\s*)activeMenu\.SetActive\(value: false\);",
                r"\1if (shopInterface != null) shopInterface.ShopEnabled(isEnabled: false);\2if ((bool)activeMenu) activeMenu.SetActive(value: false);",
                updated,
            )
            updated = updated.replace(
                "SignalMenu.SetActive(value: true);",
                "if ((bool)SignalMenu) SignalMenu.SetActive(value: true);",
            )
            updated = re.sub(
                r"shopInterface\.SelectShopCategory\(0\);\s*shopInterface\.ShopEnabled\(isEnabled:\s*true\);\s*ShopMenu\.SetActive\(value:\s*true\);",
                "if (shopInterface != null) { shopInterface.SelectShopCategory(0); shopInterface.ShopEnabled(isEnabled: true); }\n\t\t\tif ((bool)ShopMenu) ShopMenu.SetActive(value: true);",
                updated,
            )
            updated = updated.replace(
                "CommsMenu.SetActive(value: true);",
                "if ((bool)CommsMenu) CommsMenu.SetActive(value: true);",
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
            updated = updated.replace(
                "where !excludedSkins.Contains(skin)",
                "where skin != null && skin.sharedMesh != null && skin.sharedMesh.isReadable && !excludedSkins.Contains(skin)",
            )
            updated = re.sub(
                r"(internal async Task Init\(bool async\)\s*\{)",
                r"\1\n\t\t\tif (skinnedMesh == null || skinnedMesh.sharedMesh == null || !skinnedMesh.sharedMesh.isReadable || bones == null || bones.Length == 0 || skinnedMesh.sharedMaterials == null || skinnedMesh.sharedMaterials.Length == 0) { bones = Array.Empty<BoneInfo>(); return; }",
                updated,
            )
            updated = re.sub(
                r"(private IEnumerable<bool> ApplyProcessingRoutine\(bool async\)\s*\{\s*Skinfo\[\] array = skinfos;\s*foreach \(Skinfo skinfo in array\)\s*\{)",
                r"\1\n\t\t\tif (skinfo == null || skinfo.skinnedMesh == null || skinfo.skinnedMesh.sharedMesh == null || !skinfo.skinnedMesh.sharedMesh.isReadable || skinfo.bones == null || skinfo.bones.Length == 0) { continue; }",
                updated,
            )
        elif cs_file.name == "Dialogue.cs":
            updated = updated.replace(
                "if ((bool)portrait && index <= set.Portraits.Length)",
                "if ((bool)portrait && set != null && set.Portraits != null && index >= 0 && index < set.Portraits.Length)",
            )
            updated = re.sub(
                r"(protected virtual void SwitchSpriteSet\(string speakerName, DialogueSpriteSet_SO activeSet, bool isLoaded = false\)\s*\{)",
                r"\1\n\t\tif (activeSet == null && isLoaded && spriteSetQueue.Count == 0) { return; }",
                updated,
            )
            updated = re.sub(
                r"(switch \(activeSpeaker\)\s*\{\s*case Speaker\.One:\s*spriteSet = activeSet;)",
                r"if (activeSet == null) { return; }\n\t\t\1",
                updated,
            )
            updated = re.sub(
                r"(private void UpdateBlinkState\(ref Image portrait, DialogueSpriteSet_SO\.CharacterPortrait\[\] portraits, int index, DialogueSpriteSet_SO\.CharacterPortrait\.BlinkState state\)\s*\{)",
                r"\1\n\t\tif (!portrait || portraits == null || index < 0 || index >= portraits.Length) { return; }",
                updated,
            )
            updated = updated.replace(
                "portrait.sprite = spriteArray[Mathf.Clamp(portraits[index].spriteIndex, 0, spriteArray.Length - 1)];",
                "if (spriteArray != null && spriteArray.Length > 0) { portrait.sprite = spriteArray[Mathf.Clamp(portraits[index].spriteIndex, 0, spriteArray.Length - 1)]; }",
            )
            updated = re.sub(
                r"if \(shakeCharacter\)\s*\{\s*ActiveBox\.TMP_body\.ForceMeshUpdate\(\);\s*StartCoroutine\(ShakeCharacter\(alphaIndex\)\);\s*\}",
                "if (shakeCharacter && ActiveBox != null && (bool)ActiveBox.TMP_body)\n\t\t\t{\n\t\t\t\tActiveBox.TMP_body.ForceMeshUpdate();\n\t\t\t\tif (ActiveBox.TMP_body.textInfo != null && alphaIndex >= 0 && alphaIndex < ActiveBox.TMP_body.textInfo.characterCount)\n\t\t\t\t{\n\t\t\t\t\tStartCoroutine(ShakeCharacter(alphaIndex));\n\t\t\t\t}\n\t\t\t}",
                updated,
            )
            updated = _replace_brace_block(
                updated,
                r"private IEnumerator ShakeCharacter\(int charIndex,\s*float deviation = 1\.5f\)\s*\{",
                """private IEnumerator ShakeCharacter(int charIndex, float deviation = 1.5f)
\t{
\t\tif (ActiveBox == null || !ActiveBox.TMP_body || ActiveBox.TMP_body.textInfo == null || ActiveBox.TMP_body.textInfo.characterInfo == null)
\t\t{
\t\t\tyield break;
\t\t}
\t\tif (charIndex < 0 || charIndex >= ActiveBox.TMP_body.textInfo.characterCount || charIndex >= ActiveBox.TMP_body.textInfo.characterInfo.Length)
\t\t{
\t\t\tyield break;
\t\t}
\t\tTMP_CharacterInfo tMP_CharacterInfo = ActiveBox.TMP_body.textInfo.characterInfo[charIndex];
\t\tif (!tMP_CharacterInfo.isVisible || tMP_CharacterInfo.character == ' ')
\t\t{
\t\t\tyield break;
\t\t}
\t\tint vertIdx = tMP_CharacterInfo.vertexIndex;
\t\tMesh srcMesh = ActiveBox.TMP_body.mesh;
\t\tif (srcMesh == null || vertIdx < 0 || vertIdx + 3 >= srcMesh.vertexCount)
\t\t{
\t\t\tyield break;
\t\t}
\t\tVector3[] srcVerts = srcMesh.vertices;
\t\tif (srcVerts == null || vertIdx + 3 >= srcVerts.Length)
\t\t{
\t\t\tyield break;
\t\t}
\t\tVector3[] originalPositions = new Vector3[4]
\t\t{
\t\t\tsrcVerts[vertIdx],
\t\t\tsrcVerts[vertIdx + 1],
\t\t\tsrcVerts[vertIdx + 2],
\t\t\tsrcVerts[vertIdx + 3]
\t\t};
\t\twhile (!isNewLine)
\t\t{
\t\t\tif (ActiveBox == null || !ActiveBox.TMP_body || ActiveBox.TMP_body.mesh == null || ActiveBox.TMP_body.textInfo == null || ActiveBox.TMP_body.textInfo.meshInfo == null || ActiveBox.TMP_body.textInfo.meshInfo.Length == 0 || ActiveBox.TMP_body.textInfo.meshInfo[0].mesh == null)
\t\t\t{
\t\t\t\tyield break;
\t\t\t}
\t\t\tVector3[] vertices = ActiveBox.TMP_body.mesh.vertices;
\t\t\tif (vertices == null || vertIdx + 3 >= vertices.Length)
\t\t\t{
\t\t\t\tyield break;
\t\t\t}
\t\t\tVector3 vector = new Vector3(UnityEngine.Random.Range(0f - deviation, deviation), UnityEngine.Random.Range(0f - deviation, deviation), vertices[vertIdx].z);
\t\t\tvertices[vertIdx] = originalPositions[0] + vector;
\t\t\tvertices[vertIdx + 1] = originalPositions[1] + vector;
\t\t\tvertices[vertIdx + 2] = originalPositions[2] + vector;
\t\t\tvertices[vertIdx + 3] = originalPositions[3] + vector;
\t\t\tActiveBox.TMP_body.textInfo.meshInfo[0].mesh.vertices = vertices;
\t\t\tActiveBox.TMP_body.UpdateGeometry(ActiveBox.TMP_body.textInfo.meshInfo[0].mesh, 0);
\t\t\tyield return new WaitForSeconds(Mathf.Max(Time.deltaTime * 2f, 0.02f));
\t\t}
\t}""",
            )
        elif cs_file.name == "Crisis_EmiIntro.cs":
            updated = updated.replace(
                "Manager<PlayerManager>.Instance.TeleportPlayer(elevatorRef.position, elevatorRef.rotation);",
                "if (Manager<UserDataManager>.Instance != null && Manager<UserDataManager>.Instance.data.CurrentSaveSlot != null && !Manager<UserDataManager>.Instance.data.CurrentSaveSlot.info.isEmpty)\n\t\t{\n\t\t\tyield break;\n\t\t}\n\t\tManager<PlayerManager>.Instance.TeleportPlayer(elevatorRef.position, elevatorRef.rotation);",
            )
            updated = re.sub(
                r"if\s*\(\(bool\)doorController\)\s*\{\s*EnableBarrier\(\);\s*\}",
                "bool isLoadedSave = Manager<UserDataManager>.Instance != null && Manager<UserDataManager>.Instance.data.CurrentSaveSlot != null && !Manager<UserDataManager>.Instance.data.CurrentSaveSlot.info.isEmpty;\n\t\tif ((bool)doorController)\n\t\t{\n\t\t\tif (isLoadedSave)\n\t\t\t{\n\t\t\t\tDisableBarrier();\n\t\t\t\tUnlockDoor();\n\t\t\t}\n\t\t\telse\n\t\t\t{\n\t\t\t\tEnableBarrier();\n\t\t\t}\n\t\t}",
                updated,
            )
            updated = re.sub(
                r"if\s*\(\(bool\)windowTinter\)\s*\{\s*windowTinter\.ChangeTint\(0f\);\s*\}",
                "bool skipIntroTint = Manager<UserDataManager>.Instance != null && Manager<UserDataManager>.Instance.data.CurrentSaveSlot != null && !Manager<UserDataManager>.Instance.data.CurrentSaveSlot.info.isEmpty;\n\t\tif ((bool)windowTinter && !skipIntroTint)\n\t\t{\n\t\t\twindowTinter.ChangeTint(0f);\n\t\t}",
                updated,
            )
            updated = updated.replace(
                "SpawnCrateObstacle();",
                "if (Manager<UserDataManager>.Instance == null || Manager<UserDataManager>.Instance.data.CurrentSaveSlot == null || Manager<UserDataManager>.Instance.data.CurrentSaveSlot.info.isEmpty)\n\t\t{\n\t\t\tSpawnCrateObstacle();\n\t\t}",
            )
            updated = re.sub(
                r"if\s*\(Emi\.dialogue\.ContentID == 59\)\s*\{\s*Emi\.dialogue\.onDialogueConcluded\.RemoveListener\(BeginSignalTutorial\);\s*DisableBarrier\(\);",
                "DisableBarrier();\n\t\tUnlockDoor();\n\t\tif (Emi != null && Emi.dialogue != null && (Emi.dialogue.ContentID == 59 || Emi.dialogue.ContentID == 0))\n\t\t{\n\t\t\tEmi.dialogue.onDialogueConcluded.RemoveListener(BeginSignalTutorial);\n\t\t\tDisableBarrier();",
                updated,
            )
            updated = re.sub(
                r"EnableBarrier\(\);\s*isEmiWaiting = false;",
                "EnableBarrier();\n\t\tisEmiWaiting = false;\n\t\tStartCoroutine(ReleaseBarrierFailsafe());",
                updated,
            )
            if "private IEnumerator ReleaseBarrierFailsafe()" not in updated:
                failsafe_fn = """
\tprivate IEnumerator ReleaseBarrierFailsafe()
\t{
\t\tfloat waited = 0f;
\t\twhile (waited < 45f)
\t\t{
\t\t\tyield return new WaitForSeconds(1f);
\t\t\twaited += 1f;
\t\t\tif (Emi != null && Emi.dialogue != null && !Emi.dialogue.isTalking && waited >= 6f)
\t\t\t{
\t\t\t\tDisableBarrier();
\t\t\t\tUnlockDoor();
\t\t\t\tyield break;
\t\t\t}
\t\t}
\t\tDisableBarrier();
\t\tUnlockDoor();
\t}
"""
                m_class = re.search(r"public class Crisis_EmiIntro\b[^{]*\{", updated)
                if m_class:
                    depth = 0
                    end_idx = -1
                    for i in range(m_class.end() - 1, len(updated)):
                        if updated[i] == "{":
                            depth += 1
                        elif updated[i] == "}":
                            depth -= 1
                            if depth == 0:
                                end_idx = i
                                break
                    if end_idx != -1:
                        updated = updated[:end_idx] + failsafe_fn + updated[end_idx:]
        elif cs_file.name == "DestructionBuilding.cs":
            updated = re.sub(
                r'(if\s*\(vfxSize\.magnitude > 10f\)\s*\{\s*Debug\.LogWarning\("VFX Size magnitude for " \+ name \+ " is greater than 10; it is most likely incorrectly scaled"\);\s*\})',
                r"\1\n\t\tEnsureStaticVisualFallback();",
                updated,
            )
            updated = re.sub(
                r"(debrisPileContainer = pileContainer;\s*\})",
                r"\1\n\t\tEnsureStaticVisualFallback();",
                updated,
            )
            if "private void EnsureStaticVisualFallback" not in updated:
                visual_helper = """
\tprivate void EnsureStaticVisualFallback()
\t{
\t\tif ((bool)normalBuilding)
\t\t{
\t\t\tif (!normalBuilding.activeSelf)
\t\t\t{
\t\t\t\tnormalBuilding.SetActive(value: true);
\t\t\t}
\t\t\treturn;
\t\t}
\t\tif (ECS_Data.CachedBuildingCount > 0 || transform.Find("RecompCityVisual") != null)
\t\t{
\t\t\treturn;
\t\t}
\t\tGameObject src = null;
\t\tVector3 scaleFactor = Vector3.one;
\t\tif ((bool)rf_rigid && rf_rigid.gameObject != gameObject)
\t\t{
\t\t\tsrc = rf_rigid.gameObject;
\t\t}
\t\telse if (useCityPrefab && (bool)cityPrefab)
\t\t{
\t\t\tsrc = cityPrefab;
\t\t\tfloat rx = Mathf.Abs(refScale.x) > 0.0001f ? refScale.x : 1f;
\t\t\tfloat ry = Mathf.Abs(refScale.y) > 0.0001f ? refScale.y : 1f;
\t\t\tfloat rz = Mathf.Abs(refScale.z) > 0.0001f ? refScale.z : 1f;
\t\t\tscaleFactor = new Vector3(1f / rx, 1f / ry, 1f / rz);
\t\t}
\t\tif (src == null)
\t\t{
\t\t\treturn;
\t\t}
\t\tBuildLightweightVisualFromSource(src, scaleFactor);
\t}

\tprivate struct RecompCityProxyInfo
\t{
\t\tpublic Vector3 Center;
\t\tpublic Vector3 Size;
\t\tpublic Material Mat;
\t}

\tprivate static readonly System.Collections.Generic.Dictionary<int, RecompCityProxyInfo> s_recompProxyCache = new System.Collections.Generic.Dictionary<int, RecompCityProxyInfo>();
\tprivate static Mesh s_recompUnitBoxMesh;
\tprivate static Material s_recompFallbackBuildingMat;

\tprivate static Mesh GetRecompUnitBoxMesh()
\t{
\t\tif (s_recompUnitBoxMesh != null) return s_recompUnitBoxMesh;
\t\tGameObject tmp = GameObject.CreatePrimitive(PrimitiveType.Cube);
\t\tMesh srcMesh = tmp.GetComponent<MeshFilter>().sharedMesh;
\t\ts_recompUnitBoxMesh = srcMesh;
\t\tUnityEngine.Object.Destroy(tmp);
\t\treturn s_recompUnitBoxMesh;
\t}

\tprivate static Material GetRecompFallbackBuildingMat()
\t{
\t\tif (s_recompFallbackBuildingMat != null) return s_recompFallbackBuildingMat;
\t\tShader s = Shader.Find("Universal Render Pipeline/Lit");
\t\tif (s == null) s = Shader.Find("Standard");
\t\ts_recompFallbackBuildingMat = new Material(s);
\t\ts_recompFallbackBuildingMat.name = "RecompCityLowPolyMat";
\t\ts_recompFallbackBuildingMat.color = new Color(0.55f, 0.58f, 0.64f, 1f);
\t\tif (s_recompFallbackBuildingMat.HasProperty("_BaseColor")) s_recompFallbackBuildingMat.SetColor("_BaseColor", new Color(0.55f, 0.58f, 0.64f, 1f));
\t\tif (s_recompFallbackBuildingMat.HasProperty("_Smoothness")) s_recompFallbackBuildingMat.SetFloat("_Smoothness", 0.2f);
\t\ts_recompFallbackBuildingMat.enableInstancing = true;
\t\treturn s_recompFallbackBuildingMat;
\t}

\tprivate void BuildLightweightVisualFromSource(GameObject src, Vector3 scaleFactor)
\t{
\t\tint cacheKey = src.GetInstanceID();
\t\tRecompCityProxyInfo info;
\t\tif (!s_recompProxyCache.TryGetValue(cacheKey, out info))
\t\t{
\t\t\tBounds localBounds = new Bounds();
\t\t\tbool hasBounds = false;
\t\t\tMaterial chosenMat = null;
\t\t\tMatrix4x4 invRoot = src.transform.worldToLocalMatrix;
\t\t\tMeshFilter[] allFilters = src.GetComponentsInChildren<MeshFilter>(includeInactive: true);
\t\t\tif (allFilters != null)
\t\t\t{
\t\t\t\tfor (int i = 0; i < allFilters.Length; i++)
\t\t\t\t{
\t\t\t\t\tMeshFilter mf = allFilters[i];
\t\t\t\t\tif (mf == null || mf.sharedMesh == null) continue;
\t\t\t\t\tstring n = mf.gameObject.name;
\t\t\t\t\tif (n.IndexOf("debris", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t    n.IndexOf("dust", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t    n.IndexOf("vfx", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t    n.IndexOf("particle", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t    n.IndexOf("trigger", StringComparison.OrdinalIgnoreCase) >= 0)
\t\t\t\t\t{
\t\t\t\t\t\tcontinue;
\t\t\t\t\t}
\t\t\t\t\tMatrix4x4 rel = invRoot * mf.transform.localToWorldMatrix;
\t\t\t\t\tBounds b = mf.sharedMesh.bounds;
\t\t\t\t\tVector3 c = rel.MultiplyPoint3x4(b.center);
\t\t\t\t\tVector3 ext = b.extents;
\t\t\t\t\tVector3 axisX = rel.MultiplyVector(new Vector3(ext.x, 0f, 0f));
\t\t\t\t\tVector3 axisY = rel.MultiplyVector(new Vector3(0f, ext.y, 0f));
\t\t\t\t\tVector3 axisZ = rel.MultiplyVector(new Vector3(0f, 0f, ext.z));
\t\t\t\t\tVector3 worldExt = new Vector3(
\t\t\t\t\t\tMathf.Abs(axisX.x) + Mathf.Abs(axisY.x) + Mathf.Abs(axisZ.x),
\t\t\t\t\t\tMathf.Abs(axisX.y) + Mathf.Abs(axisY.y) + Mathf.Abs(axisZ.y),
\t\t\t\t\t\tMathf.Abs(axisX.z) + Mathf.Abs(axisY.z) + Mathf.Abs(axisZ.z));
\t\t\t\t\tBounds transformed = new Bounds(c, worldExt * 2f);
\t\t\t\t\tif (!hasBounds)
\t\t\t\t\t{
\t\t\t\t\t\tlocalBounds = transformed;
\t\t\t\t\t\thasBounds = true;
\t\t\t\t\t}
\t\t\t\t\telse
\t\t\t\t\t{
\t\t\t\t\t\tlocalBounds.Encapsulate(transformed);
\t\t\t\t\t}
\t\t\t\t\tif (chosenMat == null)
\t\t\t\t\t{
\t\t\t\t\t\tMeshRenderer mr = mf.GetComponent<MeshRenderer>();
\t\t\t\t\t\tif (mr != null && mr.sharedMaterials != null)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tfor (int m = 0; m < mr.sharedMaterials.Length; m++)
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\tif (mr.sharedMaterials[m] != null)
\t\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\t\tchosenMat = mr.sharedMaterials[m];
\t\t\t\t\t\t\t\t\tif (!chosenMat.enableInstancing) chosenMat.enableInstancing = true;
\t\t\t\t\t\t\t\t\tbreak;
\t\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tif (!hasBounds)
\t\t\t{
\t\t\t\treturn;
\t\t\t}
\t\t\tinfo = new RecompCityProxyInfo
\t\t\t{
\t\t\t\tCenter = localBounds.center,
\t\t\t\tSize = new Vector3(
\t\t\t\t\tMathf.Max(0.25f, localBounds.size.x),
\t\t\t\t\tMathf.Max(0.25f, localBounds.size.y),
\t\t\t\t\tMathf.Max(0.25f, localBounds.size.z)),
\t\t\t\tMat = chosenMat != null ? chosenMat : GetRecompFallbackBuildingMat()
\t\t\t};
\t\t\ts_recompProxyCache[cacheKey] = info;
\t\t}

\t\tGameObject proxy = new GameObject("RecompCityVisual");
\t\tproxy.transform.SetParent(transform, worldPositionStays: false);
\t\tproxy.transform.localPosition = Vector3.Scale(info.Center, scaleFactor);
\t\tproxy.transform.localRotation = Quaternion.identity;
\t\tproxy.transform.localScale = Vector3.Scale(info.Size, scaleFactor);
\t\tMeshFilter pmf = proxy.AddComponent<MeshFilter>();
\t\tpmf.sharedMesh = GetRecompUnitBoxMesh();
\t\tMeshRenderer pmr = proxy.AddComponent<MeshRenderer>();
\t\tpmr.sharedMaterial = info.Mat != null ? info.Mat : GetRecompFallbackBuildingMat();
\t\tpmr.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
\t\tpmr.receiveShadows = false;
\t\tpmr.lightProbeUsage = UnityEngine.Rendering.LightProbeUsage.Off;
\t\tpmr.reflectionProbeUsage = UnityEngine.Rendering.ReflectionProbeUsage.Off;
\t\tpmr.motionVectorGenerationMode = MotionVectorGenerationMode.ForceNoMotion;
\t\tnormalBuilding = proxy;
\t\tproxy.SetActive(value: true);
\t}

\tprivate static void ApplyRelativeTransform(Transform root, Transform node, Transform dst)
\t{
\t\tif (node == root || node == null)
\t\t{
\t\t\tdst.localPosition = Vector3.zero;
\t\t\tdst.localRotation = Quaternion.identity;
\t\t\tdst.localScale = Vector3.one;
\t\t\treturn;
\t\t}
\t\tvar chain = new System.Collections.Generic.List<Transform>();
\t\tTransform cur = node;
\t\twhile (cur != null && cur != root)
\t\t{
\t\t\tchain.Add(cur);
\t\t\tcur = cur.parent;
\t\t}
\t\tMatrix4x4 m = Matrix4x4.identity;
\t\tfor (int i = chain.Count - 1; i >= 0; i--)
\t\t{
\t\t\tm *= Matrix4x4.TRS(chain[i].localPosition, chain[i].localRotation, chain[i].localScale);
\t\t}
\t\tdst.localPosition = m.GetColumn(3);
\t\tdst.localRotation = m.rotation;
\t\tdst.localScale = m.lossyScale;
\t}
"""
                if "private void OnValidate()" in updated:
                    updated = re.sub(r"([ \t]*private void OnValidate\(\))", visual_helper.lstrip("\n") + r"\n\n\1", updated, count=1)
                else:
                    idx = updated.rfind("}")
                    if idx > 0:
                        updated = updated[:idx] + visual_helper + "\n}"
        elif cs_file.name == "DestructionCity.cs":
            updated = re.sub(
                r"while\s*\(ECS_Data\.CachedBuildingCount < buildings\.Length\)\s*\{\s*yield return null;\s*\}",
                "float ecsWait = 0f;\n\t\twhile (ECS_Data.CachedBuildingCount < buildings.Length && ecsWait < 2f)\n\t\t{\n\t\t\tecsWait += Time.unscaledDeltaTime;\n\t\t\tyield return null;\n\t\t}",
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


def install_embedded_liltoon(project_root: Path) -> bool:
    """Install lilToon 2.4.1 into Packages/jp.lilxyzw.liltoon as a writable embedded package."""
    pkg_dir = project_root / "Packages" / "jp.lilxyzw.liltoon"
    pkg_json = pkg_dir / "package.json"
    if (
        pkg_json.is_file()
        and '"2.4.1"' in pkg_json.read_text(encoding="utf-8", errors="replace")
        and (pkg_dir / "Shader" / "lts.shader").is_file()
    ):
        print(f"Using existing embedded lilToon 2.4.1 at {pkg_dir}")
        return True

    with tempfile.TemporaryDirectory() as tmpdir:
        clone_dir = Path(tmpdir) / "lilToon"
        cmd1 = subprocess.run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                "2.4.1",
                "--filter=blob:none",
                "--sparse",
                "https://github.com/lilxyzw/lilToon.git",
                str(clone_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if cmd1.returncode != 0:
            print(f"Warning: failed to clone lilToon 2.4.1 ({cmd1.returncode}): {cmd1.stderr.strip()}")
            return False

        cmd2 = subprocess.run(
            ["git", "-C", str(clone_dir), "sparse-checkout", "set", "Assets/lilToon"],
            capture_output=True,
            text=True,
            check=False,
        )
        src_dir = clone_dir / "Assets" / "lilToon"
        if cmd2.returncode != 0 or not (src_dir / "package.json").is_file():
            print(f"Warning: failed to checkout Assets/lilToon: {cmd2.stderr.strip()}")
            return False

        if pkg_dir.exists():
            shutil.rmtree(pkg_dir)
        pkg_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_dir, pkg_dir)
        print(f"Installed writable embedded lilToon 2.4.1 at {pkg_dir}")
        return True


def merge_manifest(project_root: Path, use_local_liltoon: bool = False) -> None:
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
    if use_local_liltoon or (project_root / "Packages" / "jp.lilxyzw.liltoon" / "package.json").is_file():
        deps["jp.lilxyzw.liltoon"] = "file:jp.lilxyzw.liltoon"
    manifest_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    lock_path = project_root / "Packages" / "packages-lock.json"
    if lock_path.is_file():
        try:
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
            lock_deps = lock_data.get("dependencies", {})
            cur = lock_deps.get("jp.lilxyzw.liltoon", {})
            if cur and cur.get("version") != deps["jp.lilxyzw.liltoon"]:
                lock_deps.pop("jp.lilxyzw.liltoon", None)
                lock_path.write_text(json.dumps(lock_data, indent=2) + "\n", encoding="utf-8")
                print("Removed mismatched jp.lilxyzw.liltoon entry from Packages/packages-lock.json")
        except Exception as exc:
            print(f"Warning: failed to inspect packages-lock.json: {exc}")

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

\t\tprivate static Material _recompRoadMaterial;

\t\tprivate void ApplyGlobalPerformanceDefaults()
\t\t{
\t\t\tQualitySettings.vSyncCount = 0;
\t\t\tApplication.targetFrameRate = 60;
\t\t\tPhysics.defaultSolverIterations = 4;
\t\t\tPhysics.defaultSolverVelocityIterations = 1;
\t\t\tTime.maximumDeltaTime = 0.1f;
\t\t\tQualitySettings.streamingMipmapsActive = true;
\t\t\tQualitySettings.streamingMipmapsMemoryBudget = 384f;
\t\t\tQualitySettings.streamingMipmapsMaxLevelReduction = 2;
\t\t}

\t\tprivate void RepairCharacterSkinnedMeshes()
\t\t{
\t\t\tShader urpLit = Shader.Find("Universal Render Pipeline/Lit");
\t\t\tif (urpLit == null)
\t\t\t{
\t\t\t\treturn;
\t\t\t}

\t\t\tSkinnedMeshRenderer[] smrs = UnityEngine.Object.FindObjectsByType<SkinnedMeshRenderer>(FindObjectsInactive.Include, FindObjectsSortMode.None);
\t\t\tint fixedMats = 0;
\t\t\tvar seen = new System.Collections.Generic.HashSet<int>();
\t\t\tfor (int i = 0; i < smrs.Length; i++)
\t\t\t{
\t\t\t\tSkinnedMeshRenderer smr = smrs[i];
\t\t\t\tif (smr == null) continue;
\t\t\t\tsmr.updateWhenOffscreen = true;
\t\t\t\tMaterial[] mats = smr.sharedMaterials;
\t\t\t\tif (mats == null) continue;
\t\t\t\tfor (int m = 0; m < mats.Length; m++)
\t\t\t\t{
\t\t\t\t\tMaterial mat = mats[m];
\t\t\t\t\tif (mat == null || !seen.Add(mat.GetInstanceID())) continue;
\t\t\t\t\tstring matName = mat.name ?? string.Empty;
\t\t\t\t\tstring sn = mat.shader != null ? mat.shader.name : string.Empty;
\t\t\t\t\tbool isOverlay = matName.IndexOf("eyelash", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t                 matName.IndexOf("lash", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t                 matName.IndexOf("blush", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t                 matName.IndexOf("tear", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t                 matName.IndexOf("glass", StringComparison.OrdinalIgnoreCase) >= 0 ||
\t\t\t\t\t                 matName.IndexOf("lens", StringComparison.OrdinalIgnoreCase) >= 0;
\t\t\t\t\tif (isOverlay) continue;

\t\t\t\t\tbool badShader = mat.shader == null ||
\t\t\t\t\t                 !mat.shader.isSupported ||
\t\t\t\t\t                 sn != "Universal Render Pipeline/Lit";
\t\t\t\t\tbool badUrpAlpha = sn == "Universal Render Pipeline/Lit" &&
\t\t\t\t\t                   ((mat.HasProperty("_Surface") && mat.GetFloat("_Surface") > 0.5f) ||
\t\t\t\t\t                    (mat.HasProperty("_AlphaClip") && mat.GetFloat("_AlphaClip") > 0.5f) ||
\t\t\t\t\t                    mat.IsKeywordEnabled("_EMISSION"));

\t\t\t\t\tif (badShader || badUrpAlpha)
\t\t\t\t\t{
\t\t\t\t\t\tTexture tex = mat.HasProperty("_BaseMap") ? mat.GetTexture("_BaseMap") : null;
\t\t\t\t\t\tif (tex == null && mat.HasProperty("_MainTex")) tex = mat.GetTexture("_MainTex");
\t\t\t\t\t\tColor col = mat.HasProperty("_BaseColor") ? mat.GetColor("_BaseColor")
\t\t\t\t\t\t          : (mat.HasProperty("_Color") ? mat.GetColor("_Color") : Color.white);
\t\t\t\t\t\tif (badShader) mat.shader = urpLit;
\t\t\t\t\t\tif (tex != null && mat.HasProperty("_BaseMap")) mat.SetTexture("_BaseMap", tex);
\t\t\t\t\t\tif (tex != null && col.r < 0.05f && col.g < 0.05f && col.b < 0.05f) col = Color.white;
\t\t\t\t\t\tcol.a = 1f;
\t\t\t\t\t\tif (mat.HasProperty("_BaseColor")) mat.SetColor("_BaseColor", col);
\t\t\t\t\t\tif (mat.HasProperty("_Surface")) mat.SetFloat("_Surface", 0f);
\t\t\t\t\t\tif (mat.HasProperty("_AlphaClip")) mat.SetFloat("_AlphaClip", 0f);
\t\t\t\t\t\tif (mat.HasProperty("_SrcBlend")) mat.SetInt("_SrcBlend", (int)UnityEngine.Rendering.BlendMode.One);
\t\t\t\t\t\tif (mat.HasProperty("_DstBlend")) mat.SetInt("_DstBlend", (int)UnityEngine.Rendering.BlendMode.Zero);
\t\t\t\t\t\tif (mat.HasProperty("_ZWrite")) mat.SetInt("_ZWrite", 1);
\t\t\t\t\t\tif (mat.HasProperty("_Cull")) mat.SetFloat("_Cull", 0f);
\t\t\t\t\t\tif (mat.HasProperty("_Smoothness")) mat.SetFloat("_Smoothness", 0.25f);
\t\t\t\t\t\tif (mat.HasProperty("_Metallic")) mat.SetFloat("_Metallic", 0f);
\t\t\t\t\t\tif (mat.HasProperty("_EmissionColor")) mat.SetColor("_EmissionColor", Color.black);
\t\t\t\t\t\tmat.DisableKeyword("_EMISSION");
\t\t\t\t\t\tmat.DisableKeyword("_ALPHATEST_ON");
\t\t\t\t\t\tmat.DisableKeyword("_SURFACE_TYPE_TRANSPARENT");
\t\t\t\t\t\tmat.renderQueue = (int)UnityEngine.Rendering.RenderQueue.Geometry;
\t\t\t\t\t\tmat.SetOverrideTag("RenderType", "Opaque");
\t\t\t\t\t\tfixedMats++;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tif (fixedMats > 0)
\t\t\t{
\t\t\t\tDebug.Log("[RecompCrushCorp] Repaired " + fixedMats + " character SkinnedMeshRenderer material(s).");
\t\t\t}
\t\t}

\t\tprivate void EnsureCityGroundRoads(Scene scene)
\t\t{
\t\t\tif (scene.name != "MainHub")
\t\t\t{
\t\t\t\treturn;
\t\t\t}
\t\t\tif (_recompRoadMaterial == null)
\t\t\t{
\t\t\t\tShader sh = Shader.Find("Universal Render Pipeline/Lit") ?? Shader.Find("Universal Render Pipeline/Unlit");
\t\t\t\tif (sh == null)
\t\t\t\t{
\t\t\t\t\treturn;
\t\t\t\t}
\t\t\t\tconst int sz = 256;
\t\t\t\tvar tex = new Texture2D(sz, sz, TextureFormat.RGBA32, true);
\t\t\t\ttex.wrapMode = TextureWrapMode.Repeat;
\t\t\t\ttex.filterMode = FilterMode.Bilinear;
\t\t\t\tvar cols = new Color32[sz * sz];
\t\t\t\tfor (int y = 0; y < sz; y++)
\t\t\t\t{
\t\t\t\t\tfor (int x = 0; x < sz; x++)
\t\t\t\t\t{
\t\t\t\t\t\tbool roadX = (x < 34 || x >= sz - 34);
\t\t\t\t\t\tbool roadY = (y < 34 || y >= sz - 34);
\t\t\t\t\t\tbool curbX = (!roadX && (x < 40 || x >= sz - 40));
\t\t\t\t\t\tbool curbY = (!roadY && (y < 40 || y >= sz - 40));
\t\t\t\t\t\tint noise = ((x * 73856093) ^ (y * 19349663)) & 15;
\t\t\t\t\t\tColor32 c;
\t\t\t\t\t\tif (roadX || roadY)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tbyte v = (byte)(34 + (noise >> 1));
\t\t\t\t\t\t\tc = new Color32(v, (byte)(v + 1), (byte)(v + 3), 255);
\t\t\t\t\t\t\tbool centerLineX = (x <= 1 || x >= sz - 2) && ((y / 12) % 2 == 0) && !roadY;
\t\t\t\t\t\t\tbool centerLineY = (y <= 1 || y >= sz - 2) && ((x / 12) % 2 == 0) && !roadX;
\t\t\t\t\t\t\tif (centerLineX || centerLineY)
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\tc = new Color32(195, 165, 65, 255);
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\telse if (curbX || curbY)
\t\t\t\t\t\t{
\t\t\t\t\t\t\tbyte v = (byte)(96 + (noise >> 1));
\t\t\t\t\t\t\tc = new Color32(v, v, (byte)(v + 2), 255);
\t\t\t\t\t\t}
\t\t\t\t\t\telse
\t\t\t\t\t\t{
\t\t\t\t\t\t\tbyte v = (byte)(64 + (noise >> 1));
\t\t\t\t\t\t\tc = new Color32(v, (byte)(v + 2), (byte)(v + 4), 255);
\t\t\t\t\t\t}
\t\t\t\t\t\tcols[y * sz + x] = c;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\ttex.SetPixels32(cols);
\t\t\t\ttex.Apply(true, true);
\t\t\t\t_recompRoadMaterial = new Material(sh);
\t\t\t\t_recompRoadMaterial.name = "RecompCityAsphaltGrid";
\t\t\t\t_recompRoadMaterial.enableInstancing = true;
\t\t\t\tif (_recompRoadMaterial.HasProperty("_BaseMap"))
\t\t\t\t{
\t\t\t\t\t_recompRoadMaterial.SetTexture("_BaseMap", tex);
\t\t\t\t\t_recompRoadMaterial.SetTextureScale("_BaseMap", new Vector2(28f, 28f));
\t\t\t\t}
\t\t\t\tif (_recompRoadMaterial.HasProperty("_BaseColor")) _recompRoadMaterial.SetColor("_BaseColor", Color.white);
\t\t\t\tif (_recompRoadMaterial.HasProperty("_Smoothness")) _recompRoadMaterial.SetFloat("_Smoothness", 0.15f);
\t\t\t}

\t\t\tint styled = 0;
\t\t\tforeach (MeshRenderer mr in FindObjectsByType<MeshRenderer>(FindObjectsInactive.Include, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (mr == null) continue;
\t\t\t\tstring n = mr.gameObject.name;
\t\t\t\tif (n.StartsWith("Ground", StringComparison.OrdinalIgnoreCase) &&
\t\t\t\t    n.IndexOf("Detector", StringComparison.OrdinalIgnoreCase) < 0 &&
\t\t\t\t    mr.bounds.size.x > 60f && mr.bounds.size.z > 60f)
\t\t\t\t{
\t\t\t\t\tMaterial cur = mr.sharedMaterial;
\t\t\t\t\tTexture curTex = cur != null ? (cur.HasProperty("_BaseMap") ? cur.GetTexture("_BaseMap") : cur.mainTexture) : null;
\t\t\t\t\tif (cur == null || curTex == null)
\t\t\t\t\t{
\t\t\t\t\t\tmr.sharedMaterial = _recompRoadMaterial;
\t\t\t\t\t\tmr.shadowCastingMode = ShadowCastingMode.Off;
\t\t\t\t\t\tmr.enabled = true;
\t\t\t\t\t\tstyled++;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tif (styled > 0)
\t\t\t{
\t\t\t\tDebug.Log("[RecompCrushCorp] Styled " + styled + " untextured city ground slab(s) with urban road asphalt grid.");
\t\t\t}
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
\t\t\tApplyScenePerformanceOptimization(scene);
\t\t\tApplyFixes(scene);
\t\t\tif (scene.name == "Title")
\t\t\t{
\t\t\t\tLogTitleUiDiagnostics();
\t\t\t}
\t\t\tyield return new WaitForSecondsRealtime(4.5f);
\t\t\tDisableBrokenVfx();
\t\t\tApplyFixes(scene);
\t\t}

\t\tprivate int DisableBrokenVfx()
\t\t{
\t\t\tint disabledVfx = 0;
\t\t\tType vfxType = Type.GetType("UnityEngine.VFX.VisualEffect, UnityEngine.VFXModule");
\t\t\tif (vfxType == null)
\t\t\t{
\t\t\t\treturn 0;
\t\t\t}
\t\t\tvar assetProp = vfxType.GetProperty("visualEffectAsset");
\t\t\tforeach (UnityEngine.Object obj in FindObjectsByType(vfxType, FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (obj is Behaviour behaviour && behaviour.enabled)
\t\t\t\t{
\t\t\t\t\tobject asset = assetProp != null ? assetProp.GetValue(obj, null) : null;
\t\t\t\t\tif (asset == null || QualitySettings.GetQualityLevel() <= 2)
\t\t\t\t\t{
\t\t\t\t\t\tbehaviour.enabled = false;
\t\t\t\t\t\tdisabledVfx++;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\treturn disabledVfx;
\t\t}

\t\tprivate void ApplyScenePerformanceOptimization(Scene scene)
\t\t{
\t\t\t_throttledPreviewCameras.Clear();
\t\t\tbool aggressivePerf = QualitySettings.GetQualityLevel() <= 2;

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
\t\t\tint culledShadowCasters = 0;
\t\t\tif (aggressivePerf)
\t\t\t{
\t\t\t\tforeach (Light lightComp in FindObjectsByType<Light>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t\t{
\t\t\t\t\tif (lightComp.type != LightType.Directional && lightComp.shadows != LightShadows.None)
\t\t\t\t\t{
\t\t\t\t\t\tlightComp.shadows = LightShadows.None;
\t\t\t\t\t\tdisabledLightShadows++;
\t\t\t\t\t}
\t\t\t\t}

\t\t\t\tforeach (MeshRenderer mr in FindObjectsByType<MeshRenderer>(FindObjectsInactive.Exclude, FindObjectsSortMode.None))
\t\t\t\t{
\t\t\t\t\tif (mr.shadowCastingMode != ShadowCastingMode.Off && mr.bounds.size.sqrMagnitude < 1.2f)
\t\t\t\t\t{
\t\t\t\t\t\tmr.shadowCastingMode = ShadowCastingMode.Off;
\t\t\t\t\t\tculledShadowCasters++;
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}

\t\t\tint disabledVfx = DisableBrokenVfx();
\t\t\tEnsureCityGroundRoads(scene);
\t\t\tRepairCharacterSkinnedMeshes();

\t\t\tif (disabledLightShadows > 0 || culledShadowCasters > 0 || disabledVfx > 0 || _throttledPreviewCameras.Count > 0)
\t\t\t{
\t\t\t\tDebug.Log("[RecompCrushCorp] Optimized scene " + scene.name +
\t\t\t\t          ": lightShadowsDisabled=" + disabledLightShadows +
\t\t\t\t          ", smallShadowCastersCulled=" + culledShadowCasters +
\t\t\t\t          ", brokenVfxDisabled=" + disabledVfx +
\t\t\t\t          ", throttledPreviewCams=" + _throttledPreviewCameras.Count +
\t\t\t\t          ", quality=" + QualitySettings.GetQualityLevel());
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

\t\t\tforeach (Image img in FindObjectsByType<Image>(FindObjectsInactive.Include, FindObjectsSortMode.None))
\t\t\t{
\t\t\t\tif (img.name.IndexOf("Portrait", StringComparison.OrdinalIgnoreCase) >= 0 &&
\t\t\t\t    img.sprite != null && img.enabled && img.color.a <= 0.01f)
\t\t\t\t{
\t\t\t\t\tColor c = img.color;
\t\t\t\t\tc.a = 1f;
\t\t\t\t\timg.color = c;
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


def remove_broken_compute_stubs(assets_dir: Path) -> None:
    removed = 0
    for asset_path in list(assets_dir.rglob("LatticeCompute.asset")):
        if asset_path.is_file():
            asset_path.unlink()
            meta = asset_path.with_name(asset_path.name + ".meta")
            if meta.exists():
                meta.unlink()
            removed += 1
            print(f"Removed broken compute shader stub: {asset_path}")
    if removed:
        print(f"Removed {removed} broken LatticeCompute stub(s)")


def resolve_case_insensitive_asset_collisions(assets_dir: Path) -> int:
    """Rename assets that collide only by filename casing on Linux ext4.

    Unity's AssetDatabase is strictly case-insensitive and silently ignores
    ALL files in a case-only collision (causing missing meshes like Emi's
    body/face/hair/eyes/belt/button and missing textures like body.png/face.png).
    Renaming colliding files together with their .meta files preserves their
    GUIDs so every prefab, scene, and material reference resolves cleanly.
    """
    renamed = 0
    # Walk bottom-up so child collisions are resolved before parent directory renames.
    for root_str, dirnames, filenames in os.walk(assets_dir, topdown=False):
        dirpath = Path(root_str)
        rel_parts = dirpath.relative_to(assets_dir).parts
        if rel_parts and rel_parts[0] == "Scripts":
            continue

        entries = [dirpath / name for name in dirnames] + [
            dirpath / name for name in filenames if not name.endswith(".meta")
        ]
        if len(entries) < 2:
            continue

        groups: dict[str, list[Path]] = {}
        used_lower: set[str] = set()
        for entry in entries:
            key = entry.name.lower()
            used_lower.add(key)
            groups.setdefault(key, []).append(entry)

        for key, group in sorted(groups.items()):
            if len(group) < 2:
                continue
            group.sort(key=lambda p: p.name)
            for p in group[1:]:
                if p.is_dir():
                    stem, suffix = p.name, ""
                else:
                    stem, suffix = p.stem, p.suffix
                idx = 1
                while True:
                    candidate_name = f"{stem}__case{idx}{suffix}"
                    if candidate_name.lower() not in used_lower:
                        break
                    idx += 1
                new_path = p.with_name(candidate_name)
                p.rename(new_path)
                used_lower.add(candidate_name.lower())

                old_meta = p.with_name(p.name + ".meta")
                if old_meta.exists():
                    new_meta = new_path.with_name(new_path.name + ".meta")
                    old_meta.rename(new_meta)

                renamed += 1
                print(
                    f"Resolved case collision: {p.relative_to(assets_dir)} -> {new_path.relative_to(assets_dir)}"
                )

    print(f"Resolved {renamed} case-insensitive asset collision(s) under {assets_dir}")
    return renamed


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: prepare_unity_project.py <unity-project-root>", file=sys.stderr)
        return 2
    project_root = Path(sys.argv[1]).resolve()
    assets_dir = project_root / "Assets"
    if not assets_dir.is_dir():
        print(f"Assets directory missing under {project_root}", file=sys.stderr)
        return 1

    resolve_case_insensitive_asset_collisions(assets_dir)
    patch_scripts(assets_dir)
    write_runtime_input_bootstrap(assets_dir)
    remove_broken_compute_stubs(assets_dir)
    remove_windows_only_native_plugins(assets_dir)
    export_note = project_root / "CrushPluginScriptMap.json"
    if not export_note.exists():
        print("Warning: CrushPluginScriptMap.json not found before removing duplicate Unity DLLs")
    remove_duplicate_unity_plugins(assets_dir)
    process_dummy_shaders(project_root, assets_dir)
    transcode_videos_to_webm(assets_dir)
    enable_unsafe_compilation(project_root, assets_dir)
    use_local_liltoon = install_embedded_liltoon(project_root)
    merge_manifest(project_root, use_local_liltoon=use_local_liltoon)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
