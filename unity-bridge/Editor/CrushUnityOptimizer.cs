#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using Debug = UnityEngine.Debug;

namespace RecompCrushCorp.Editor
{
    /// <summary>
    /// Applies lightweight texture/audio compression presets, repairs missing/dummy
    /// shaders (including foliage alpha-clip, transparency, and skybox fallbacks),
    /// and validates materials, characters, and environment assets inside Unity Editor.
    /// </summary>
    public static class CrushUnityOptimizer
    {
        private const int LinuxMaxTextureSize = 1024;
        private const int AndroidMaxTextureSize = 1024;
        private const float VorbisQuality = 0.6f;
        private const double StreamingAudioThresholdSeconds = 5.0;
        private const string ErrorShaderName = "Hidden/InternalErrorShader";
        private const string DummyShaderPrefix = "Hidden/";
        private const string SkyboxShaderName = "OccaSoftware/SuperSimpleSkybox";

        private static readonly Regex JsonMapEntryRegex = new Regex(
            "\"([0-9a-fA-F]{32})\"\\s*:\\s*\"([^\"]+)\"",
            RegexOptions.Compiled);

        private static readonly Regex MaterialShaderGuidRegex = new Regex(
            @"m_Shader:\s*\{fileID:\s*-?\d+,\s*guid:\s*([0-9a-fA-F]{32}),\s*type:\s*\d+\}",
            RegexOptions.Compiled);

        public sealed class ValidationSummary
        {
            public int MaterialCount { get; }
            public int RepairedMaterialCount { get; }
            public int BrokenMaterialCount { get; }
            public int DummyShaderCount { get; }
            public int AnimatorCount { get; }
            public int SceneCount { get; }

            public ValidationSummary(
                int materialCount,
                int repairedMaterialCount,
                int brokenMaterialCount,
                int dummyShaderCount,
                int animatorCount,
                int sceneCount)
            {
                MaterialCount = materialCount;
                RepairedMaterialCount = repairedMaterialCount;
                BrokenMaterialCount = brokenMaterialCount;
                DummyShaderCount = dummyShaderCount;
                AnimatorCount = animatorCount;
                SceneCount = sceneCount;
            }
        }

        [MenuItem("RecompCrushCorp/Optimize Assets (Linux + Android)")]
        public static void ApplyLightweightOptimization()
        {
            OptimizeTextures();
            OptimizeAudioClips();
            AssetDatabase.SaveAssets();
            ReleaseEditorMemory();
            Debug.Log("[RecompCrushCorp] Texture and audio optimization pass complete.");
        }

        public static void ReleaseEditorMemory()
        {
            EditorUtility.UnloadUnusedAssetsImmediate(true);
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();
        }

        public static ValidationSummary ValidateProjectAssets()
        {
            EnsureInputSystemEnabled();
            EnsureTmpShadersExtracted();
            EnsureUrpPostProcessAssets();

            Shader lilToonShader = null;
            Shader lilToonCutoutShader = null;
            Shader lilToonTransparentShader = null;
            Debug.Log("[RecompCrushCorp] Converting lilToon materials to URP/Lit for Unity 6 Vulkan compatibility and fast builds.");
            Shader urpLitShader = Shader.Find("Universal Render Pipeline/Lit");
            Shader urpUnlitShader = Shader.Find("Universal Render Pipeline/Unlit");
            Shader tmpSdfShader = Shader.Find("TextMeshPro/Distance Field")
                                  ?? Shader.Find("TextMeshPro/Mobile/Distance Field")
                                  ?? Shader.Find("Hidden/TextCore/Distance Field SSD");

            Dictionary<string, string> dummyShaderMap = LoadDummyShaderMap();

            string[] materialGuids = AssetDatabase.FindAssets("t:Material", new[] { "Assets" });
            int repairedMaterials = 0;
            int brokenMaterials = 0;
            int dummyShaders = 0;

            int scanned = 0;
            foreach (string guid in materialGuids)
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                Material mat = AssetDatabase.LoadAssetAtPath<Material>(path);
                if (mat == null)
                {
                    brokenMaterials++;
                    Debug.LogError("[RecompCrushCorp] Null material at " + path);
                    continue;
                }

                string origShaderName = ResolveOriginalShaderName(path, mat, dummyShaderMap);
                string currentShaderName = mat.shader != null ? mat.shader.name : string.Empty;
                bool isCurrentLilToonShader = !string.IsNullOrEmpty(currentShaderName) &&
                                              (currentShaderName.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                               currentShaderName.IndexOf("ltspass", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                               currentShaderName.StartsWith("_lil/", StringComparison.OrdinalIgnoreCase));
                bool isLilToon = isCurrentLilToonShader ||
                                 (!string.IsNullOrEmpty(origShaderName) &&
                                  (origShaderName.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                   origShaderName.IndexOf("ltspass", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                   origShaderName.StartsWith("_lil/", StringComparison.OrdinalIgnoreCase))) ||
                                 mat.HasProperty("_lilToonVersion") ||
                                 mat.HasProperty("_ShadowBorder");

                bool isRetainedCustomDummy = !string.IsNullOrEmpty(origShaderName) &&
                                             !string.Equals(origShaderName, SkyboxShaderName, StringComparison.OrdinalIgnoreCase) &&
                                             mat.shader != null &&
                                             string.Equals(mat.shader.name, origShaderName, StringComparison.Ordinal);

                bool isBrokenSdfMaterial = mat.name.IndexOf("SDF", StringComparison.OrdinalIgnoreCase) >= 0 &&
                                           (mat.shader == null ||
                                            !mat.HasProperty("_Stencil") ||
                                            (mat.shader.name.IndexOf("TextMeshPro", StringComparison.OrdinalIgnoreCase) < 0 &&
                                             mat.shader.name.IndexOf("TextCore", StringComparison.OrdinalIgnoreCase) < 0));

                bool isWrongLilToonCutout = isLilToon && isCurrentLilToonShader;

                bool isUnsupportedShader = mat.shader != null && !mat.shader.isSupported;

                bool needsRepair = mat.shader == null ||
                                   string.Equals(mat.shader.name, ErrorShaderName, StringComparison.Ordinal) ||
                                   isRetainedCustomDummy ||
                                   isBrokenSdfMaterial ||
                                   isWrongLilToonCutout ||
                                   isUnsupportedShader;

                if (needsRepair)
                {
                    if (RepairMaterial(
                        mat,
                        path,
                        origShaderName,
                        isLilToon,
                        lilToonShader,
                        lilToonCutoutShader,
                        lilToonTransparentShader,
                        urpLitShader,
                        urpUnlitShader,
                        tmpSdfShader))
                    {
                        EditorUtility.SetDirty(mat);
                        repairedMaterials++;
                    }
                }

                if (mat.shader == null || string.Equals(mat.shader.name, ErrorShaderName, StringComparison.Ordinal))
                {
                    brokenMaterials++;
                    Debug.LogError("[RecompCrushCorp] Unresolved shader on material " + path);
                }
                else if (mat.shader.name.StartsWith(DummyShaderPrefix, StringComparison.Ordinal) &&
                         mat.shader.name.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) < 0 &&
                         mat.shader.name.IndexOf("VFX", StringComparison.OrdinalIgnoreCase) < 0 &&
                         mat.shader.name.IndexOf("TerrainEngine", StringComparison.OrdinalIgnoreCase) < 0 &&
                         mat.shader.name.IndexOf("TextCore", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    dummyShaders++;
                    Debug.LogWarning("[RecompCrushCorp] Hidden/dummy shader '" + mat.shader.name + "' on " + path);
                }

                if (mat.shader != null &&
                    !mat.enableInstancing &&
                    (string.Equals(mat.shader.name, "Universal Render Pipeline/Lit", StringComparison.Ordinal) ||
                     string.Equals(mat.shader.name, "Universal Render Pipeline/Simple Lit", StringComparison.Ordinal) ||
                     string.Equals(mat.shader.name, "Universal Render Pipeline/Unlit", StringComparison.Ordinal)))
                {
                    mat.enableInstancing = true;
                    EditorUtility.SetDirty(mat);
                    repairedMaterials++;
                }

                scanned++;
                if (scanned % 150 == 0)
                {
                    EditorUtility.UnloadUnusedAssetsImmediate(true);
                }
            }

            RepairTmpFontMaterials(tmpSdfShader);
            EnsureDialogueSpriteSetsInResources();
            OptimizeUrpQualitySettings();
            EnsureAlwaysIncludedShaders();

            if (repairedMaterials > 0)
            {
                AssetDatabase.SaveAssets();
            }

            ReleaseEditorMemory();

            string[] animatorGuids = AssetDatabase.FindAssets("t:RuntimeAnimatorController");
            string[] sceneGuids = AssetDatabase.FindAssets("t:Scene");

            var summary = new ValidationSummary(
                materialGuids.Length,
                repairedMaterials,
                brokenMaterials,
                dummyShaders,
                animatorGuids.Length,
                sceneGuids.Length);

            Debug.Log(
                "[RecompCrushCorp] Validation: materials=" + summary.MaterialCount +
                ", repaired=" + summary.RepairedMaterialCount +
                ", broken=" + summary.BrokenMaterialCount +
                ", dummyShaders=" + summary.DummyShaderCount +
                ", animators=" + summary.AnimatorCount +
                ", scenes=" + summary.SceneCount);

            return summary;
        }

        private static Dictionary<string, string> LoadDummyShaderMap()
        {
            var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string projectRoot = Directory.GetParent(Application.dataPath).FullName;
            string mapPath = Path.Combine(projectRoot, "CrushDummyShaderMap.json");
            if (!File.Exists(mapPath))
            {
                return map;
            }

            string json = File.ReadAllText(mapPath);
            foreach (Match m in JsonMapEntryRegex.Matches(json))
            {
                map[m.Groups[1].Value.ToLowerInvariant()] = m.Groups[2].Value;
            }
            return map;
        }

        private static string ResolveOriginalShaderName(
            string assetPath,
            Material mat,
            Dictionary<string, string> dummyShaderMap)
        {
            if (dummyShaderMap.Count > 0 && !string.IsNullOrEmpty(assetPath) && assetPath.StartsWith("Assets/", StringComparison.OrdinalIgnoreCase))
            {
                string fullPath = Path.Combine(Directory.GetParent(Application.dataPath).FullName, assetPath);
                if (File.Exists(fullPath))
                {
                    string text = File.ReadAllText(fullPath);
                    Match m = MaterialShaderGuidRegex.Match(text);
                    if (m.Success && dummyShaderMap.TryGetValue(m.Groups[1].Value.ToLowerInvariant(), out string mapped))
                    {
                        return mapped;
                    }
                }
            }

            return mat.shader != null ? mat.shader.name : string.Empty;
        }

        private static bool RepairMaterial(
            Material mat,
            string path,
            string origShaderName,
            bool isLilToon,
            Shader lilToonShader,
            Shader lilToonCutoutShader,
            Shader lilToonTransparentShader,
            Shader urpLitShader,
            Shader urpUnlitShader,
            Shader tmpSdfShader)
        {
            Texture mainTex = ReadFirstTexture(mat, "_BaseMap", "_MainTex");
            Vector2 texScale = mat.HasProperty("_BaseMap") ? mat.GetTextureScale("_BaseMap")
                : (mat.HasProperty("_MainTex") ? mat.GetTextureScale("_MainTex") : Vector2.one);
            Vector2 texOffset = mat.HasProperty("_BaseMap") ? mat.GetTextureOffset("_BaseMap")
                : (mat.HasProperty("_MainTex") ? mat.GetTextureOffset("_MainTex") : Vector2.zero);
            Color baseColor = mat.HasProperty("_BaseColor") ? mat.GetColor("_BaseColor")
                : (mat.HasProperty("_Color") ? mat.GetColor("_Color") : Color.white);
            Texture bumpMap = ReadFirstTexture(mat, "_BumpMap");
            Texture emissionMap = ReadFirstTexture(mat, "_EmissionMap");
            Color emissionColor = mat.HasProperty("_EmissionColor") ? mat.GetColor("_EmissionColor") : Color.black;
            float cutoff = mat.HasProperty("_Cutoff") ? mat.GetFloat("_Cutoff") : 0f;
            bool hasCutoffProp = mat.HasProperty("_Cutoff");
            int oldQueue = mat.renderQueue;

            bool isCutout = IsCutoutMaterial(path, mat.name, origShaderName, isLilToon, hasCutoffProp, cutoff, oldQueue);
            bool isTransparent = !isCutout && IsTransparentMaterial(path, mat.name, origShaderName, isLilToon, oldQueue);

            Shader fallback = ChooseFallbackShader(
                mat,
                origShaderName,
                isLilToon,
                isCutout,
                isTransparent,
                lilToonShader,
                lilToonCutoutShader,
                lilToonTransparentShader,
                urpLitShader,
                urpUnlitShader,
                tmpSdfShader);

            if (fallback == null)
            {
                return false;
            }

            mat.shader = fallback;

            if (mainTex != null && mat.HasProperty("_BaseMap"))
            {
                mat.SetTexture("_BaseMap", mainTex);
                mat.SetTextureScale("_BaseMap", texScale);
                mat.SetTextureOffset("_BaseMap", texOffset);
            }
            if (mat.HasProperty("_BaseColor"))
            {
                Color targetColor = baseColor;
                if (isLilToon)
                {
                    if (mainTex != null && targetColor.r < 0.05f && targetColor.g < 0.05f && targetColor.b < 0.05f)
                    {
                        targetColor = Color.white;
                    }
                    targetColor.a = 1f;
                }
                mat.SetColor("_BaseColor", targetColor);
            }
            if (bumpMap != null && mat.HasProperty("_BumpMap") && mat.GetTexture("_BumpMap") == null)
            {
                mat.SetTexture("_BumpMap", bumpMap);
                mat.EnableKeyword("_NORMALMAP");
            }
            if (isLilToon)
            {
                if (mat.HasProperty("_EmissionColor")) mat.SetColor("_EmissionColor", Color.black);
                mat.DisableKeyword("_EMISSION");
            }
            else if (emissionMap != null && mat.HasProperty("_EmissionMap") && mat.GetTexture("_EmissionMap") == null)
            {
                mat.SetTexture("_EmissionMap", emissionMap);
                if (mat.HasProperty("_EmissionColor"))
                {
                    mat.SetColor("_EmissionColor", emissionColor);
                }
                mat.EnableKeyword("_EMISSION");
            }

            bool isLilToonOverlay = isLilToon &&
                                    (mat.name.IndexOf("eyelash", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                     mat.name.IndexOf("lash", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                     mat.name.IndexOf("blush", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                     mat.name.IndexOf("tear", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                     mat.name.IndexOf("glass", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                     mat.name.IndexOf("lens", StringComparison.OrdinalIgnoreCase) >= 0);

            if (isLilToon && !isLilToonOverlay)
            {
                if (mat.HasProperty("_Surface")) mat.SetFloat("_Surface", 0f);
                if (mat.HasProperty("_AlphaClip")) mat.SetFloat("_AlphaClip", 0f);
                if (mat.HasProperty("_SrcBlend")) mat.SetInt("_SrcBlend", (int)BlendMode.One);
                if (mat.HasProperty("_DstBlend")) mat.SetInt("_DstBlend", (int)BlendMode.Zero);
                if (mat.HasProperty("_ZWrite")) mat.SetInt("_ZWrite", 1);
                if (mat.HasProperty("_Cull")) mat.SetFloat("_Cull", 0f);
                if (mat.HasProperty("_Smoothness")) mat.SetFloat("_Smoothness", 0.25f);
                if (mat.HasProperty("_Metallic")) mat.SetFloat("_Metallic", 0f);
                mat.DisableKeyword("_ALPHATEST_ON");
                mat.DisableKeyword("_SURFACE_TYPE_TRANSPARENT");
                mat.renderQueue = (int)RenderQueue.Geometry;
                mat.SetOverrideTag("RenderType", "Opaque");
            }
            else if (isCutout && (fallback == urpLitShader || fallback == urpUnlitShader))
            {
                if (mat.HasProperty("_Surface")) mat.SetFloat("_Surface", 0f);
                if (mat.HasProperty("_AlphaClip")) mat.SetFloat("_AlphaClip", 1f);
                if (mat.HasProperty("_Cutoff")) mat.SetFloat("_Cutoff", cutoff > 0.01f ? cutoff : 0.4f);
                if (mat.HasProperty("_Cull")) mat.SetFloat("_Cull", 0f);
                mat.EnableKeyword("_ALPHATEST_ON");
                mat.SetOverrideTag("RenderType", "TransparentCutout");
                mat.renderQueue = (int)RenderQueue.AlphaTest;
            }
            else if (isTransparent && (fallback == urpLitShader || fallback == urpUnlitShader))
            {
                if (mat.HasProperty("_Surface")) mat.SetFloat("_Surface", 1f);
                if (mat.HasProperty("_Blend")) mat.SetFloat("_Blend", 0f);
                if (mat.HasProperty("_SrcBlend")) mat.SetInt("_SrcBlend", (int)BlendMode.SrcAlpha);
                if (mat.HasProperty("_DstBlend")) mat.SetInt("_DstBlend", (int)BlendMode.OneMinusSrcAlpha);
                if (mat.HasProperty("_ZWrite")) mat.SetInt("_ZWrite", 0);
                mat.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
                mat.SetOverrideTag("RenderType", "Transparent");
                mat.renderQueue = (int)RenderQueue.Transparent;

                bool isWater = (!string.IsNullOrEmpty(origShaderName) &&
                                origShaderName.IndexOf("WaterShader", StringComparison.OrdinalIgnoreCase) >= 0) ||
                               string.Equals(mat.name, "Water_mat_01", StringComparison.OrdinalIgnoreCase);
                if (isWater && mainTex == null)
                {
                    var waterColor = new Color(0.06f, 0.24f, 0.42f, 0.82f);
                    if (mat.HasProperty("_BaseColor")) mat.SetColor("_BaseColor", waterColor);
                    if (mat.HasProperty("_Color")) mat.SetColor("_Color", waterColor);
                    if (mat.HasProperty("_Smoothness")) mat.SetFloat("_Smoothness", 0.85f);
                    if (mat.HasProperty("_Metallic")) mat.SetFloat("_Metallic", 0.05f);
                }
            }

            return true;
        }

        private static Texture ReadFirstTexture(Material mat, params string[] names)
        {
            foreach (string prop in names)
            {
                if (mat.HasProperty(prop))
                {
                    Texture t = mat.GetTexture(prop);
                    if (t != null)
                    {
                        return t;
                    }
                }
            }
            return null;
        }

        private static bool IsCutoutMaterial(
            string path,
            string matName,
            string origShaderName,
            bool isLilToon,
            bool hasCutoffProp,
            float cutoff,
            int renderQueue)
        {
            if (isLilToon)
            {
                if (!string.IsNullOrEmpty(origShaderName) &&
                    origShaderName.IndexOf("Cutout", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    return true;
                }
                return renderQueue >= 2400 && renderQueue <= 2600;
            }
            if (hasCutoffProp && cutoff > 0.01f)
            {
                return true;
            }
            if (renderQueue >= 2400 && renderQueue <= 2600)
            {
                return true;
            }
            string combined = (origShaderName ?? "") + " " + (matName ?? "") + " " + (path ?? "");
            return ContainsAnyIgnoreCase(
                combined,
                "Cutout",
                "AlphaTest",
                "BillboardWaving",
                "WavingDoublePass",
                "BillboardTree",
                "Foliage",
                "Leaf",
                "Leaves",
                "Grass",
                "Bush",
                "Shrub",
                "Branch",
                "Tree");
        }

        private static bool IsTransparentMaterial(
            string path,
            string matName,
            string origShaderName,
            bool isLilToon,
            int renderQueue)
        {
            if (isLilToon)
            {
                if (!string.IsNullOrEmpty(origShaderName) &&
                    origShaderName.IndexOf("Transparent", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    return true;
                }
                return renderQueue >= 2900;
            }
            if (renderQueue >= 2900)
            {
                return true;
            }
            string combined = (origShaderName ?? "") + " " + (matName ?? "") + " " + (path ?? "");
            return ContainsAnyIgnoreCase(
                combined,
                "Transparent",
                "AlphaScroll",
                "Water",
                "Glass",
                "Fresnel",
                "ForceField",
                "Particles/",
                "Fade",
                "NewDissolve");
        }

        private static bool ContainsAnyIgnoreCase(string haystack, params string[] needles)
        {
            foreach (string n in needles)
            {
                if (haystack.IndexOf(n, StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    return true;
                }
            }
            return false;
        }

        private static Shader ChooseFallbackShader(
            Material mat,
            string origShaderName,
            bool isLilToon,
            bool isCutout,
            bool isTransparent,
            Shader lilToonShader,
            Shader lilToonCutoutShader,
            Shader lilToonTransparentShader,
            Shader urpLitShader,
            Shader urpUnlitShader,
            Shader tmpSdfShader)
        {
            if (!string.IsNullOrEmpty(origShaderName) &&
                !string.Equals(origShaderName, ErrorShaderName, StringComparison.Ordinal))
            {
                Shader direct = Shader.Find(origShaderName) ?? Shader.Find("Hidden/" + origShaderName);
                if (direct != null &&
                    !string.Equals(direct.name, ErrorShaderName, StringComparison.Ordinal) &&
                    direct.isSupported &&
                    !origShaderName.StartsWith("Shader Graphs/", StringComparison.OrdinalIgnoreCase))
                {
                    return direct;
                }

                if (origShaderName.IndexOf("TMP_SDF", StringComparison.OrdinalIgnoreCase) >= 0 ||
                    origShaderName.IndexOf("TextMeshPro", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    if (origShaderName.IndexOf("Mobile", StringComparison.OrdinalIgnoreCase) >= 0)
                    {
                        Shader mobileSdf = Shader.Find("TextMeshPro/Mobile/Distance Field");
                        if (mobileSdf != null)
                        {
                            return mobileSdf;
                        }
                    }

                    if (tmpSdfShader != null)
                    {
                        return tmpSdfShader;
                    }
                }
            }

            if (mat.name.IndexOf("SDF", StringComparison.OrdinalIgnoreCase) >= 0 && tmpSdfShader != null)
            {
                return tmpSdfShader;
            }

            if (mat.name.IndexOf("Sprite", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                Shader spriteShader = Shader.Find("Sprites/Default");
                if (spriteShader != null && !string.Equals(spriteShader.name, ErrorShaderName, StringComparison.Ordinal))
                {
                    return spriteShader;
                }
            }

            if (isLilToon)
            {
                if (isCutout && lilToonCutoutShader != null && lilToonCutoutShader.isSupported) return lilToonCutoutShader;
                if (isTransparent && lilToonTransparentShader != null && lilToonTransparentShader.isSupported) return lilToonTransparentShader;
                if (lilToonShader != null && lilToonShader.isSupported) return lilToonShader;
            }

            if (mat.HasProperty("_FaceColor") && mat.HasProperty("_OutlineWidth") && tmpSdfShader != null)
            {
                return tmpSdfShader;
            }

            if (!string.IsNullOrEmpty(origShaderName) &&
                ContainsAnyIgnoreCase(origShaderName, "Unlit", "AlphaScroll", "Particles/Unlit", "ForceField"))
            {
                if (urpUnlitShader != null)
                {
                    return urpUnlitShader;
                }
            }

            if (urpLitShader != null)
            {
                return urpLitShader;
            }

            return urpUnlitShader;
        }

        private static void EnsureTmpShadersExtracted()
        {
            if (Shader.Find("TextMeshPro/Distance Field") != null &&
                Shader.Find("TextMeshPro/Mobile/Distance Field") != null)
            {
                return;
            }

            string projectRoot = Directory.GetParent(Application.dataPath).FullName;
            string packagePath = FindTmpEssentialPackage(projectRoot);
            if (string.IsNullOrEmpty(packagePath))
            {
                Debug.LogWarning("[RecompCrushCorp] TMP Essential Resources.unitypackage not found.");
                return;
            }

            string tempExtractDir = Path.Combine(Path.GetTempPath(), "crush_tmp_pkg_" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(tempExtractDir);
            try
            {
                var psi = new ProcessStartInfo("tar", $"-xzf \"{packagePath}\" -C \"{tempExtractDir}\"")
                {
                    UseShellExecute = false,
                    RedirectStandardError = true,
                    CreateNoWindow = true
                };
                using (Process proc = Process.Start(psi))
                {
                    proc.WaitForExit();
                    if (proc.ExitCode != 0)
                    {
                        Debug.LogWarning("[RecompCrushCorp] Failed to extract TMP Essential Resources: " + proc.StandardError.ReadToEnd());
                        return;
                    }
                }

                int copied = 0;
                foreach (string guidDir in Directory.GetDirectories(tempExtractDir))
                {
                    string pathnameFile = Path.Combine(guidDir, "pathname");
                    string assetFile = Path.Combine(guidDir, "asset");
                    if (!File.Exists(pathnameFile) || !File.Exists(assetFile))
                    {
                        continue;
                    }

                    string rawPath = File.ReadAllLines(pathnameFile)[0].Trim().Replace('\\', '/');
                    if (!rawPath.EndsWith(".shader", StringComparison.OrdinalIgnoreCase) &&
                        !rawPath.EndsWith(".cginc", StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }

                    string destRel = rawPath.StartsWith("Assets/", StringComparison.OrdinalIgnoreCase)
                        ? rawPath
                        : "Assets/TextMesh Pro/Shaders/" + Path.GetFileName(rawPath);
                    string destFull = Path.Combine(projectRoot, destRel);
                    Directory.CreateDirectory(Path.GetDirectoryName(destFull));
                    File.Copy(assetFile, destFull, true);

                    string metaFile = Path.Combine(guidDir, "asset.meta");
                    if (File.Exists(metaFile))
                    {
                        File.Copy(metaFile, destFull + ".meta", true);
                    }
                    copied++;
                }

                if (copied > 0)
                {
                    Debug.Log("[RecompCrushCorp] Extracted " + copied + " TMP shaders/cgincs from TMP Essential Resources.");
                    AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
                }
            }
            catch (Exception ex)
            {
                Debug.LogWarning("[RecompCrushCorp] Exception extracting TMP shaders: " + ex.Message);
            }
            finally
            {
                if (Directory.Exists(tempExtractDir))
                {
                    Directory.Delete(tempExtractDir, true);
                }
            }
        }

        private static string FindTmpEssentialPackage(string projectRoot)
        {
            string[] searchRoots = new[]
            {
                Path.Combine(projectRoot, "Packages"),
                Path.Combine(projectRoot, "Library", "PackageCache")
            };

            foreach (string root in searchRoots)
            {
                if (!Directory.Exists(root))
                {
                    continue;
                }

                foreach (string dir in Directory.GetDirectories(root, "com.unity.ugui*", SearchOption.TopDirectoryOnly))
                {
                    string candidate = Path.Combine(dir, "Package Resources", "TMP Essential Resources.unitypackage");
                    if (File.Exists(candidate))
                    {
                        return candidate;
                    }
                }
            }

            return null;
        }

        private static void EnsureUrpPostProcessAssets()
        {
            RenderPipelineAsset fallbackRp = GraphicsSettings.defaultRenderPipeline ?? QualitySettings.renderPipeline;
            if (fallbackRp == null && QualitySettings.names != null)
            {
                for (int q = QualitySettings.names.Length - 1; q >= 0; q--)
                {
                    fallbackRp = QualitySettings.GetRenderPipelineAssetAt(q);
                    if (fallbackRp != null)
                    {
                        break;
                    }
                }
            }

            if (GraphicsSettings.defaultRenderPipeline == null && fallbackRp != null)
            {
                GraphicsSettings.defaultRenderPipeline = fallbackRp;
                UnityEngine.Object gsAsset = GraphicsSettings.GetGraphicsSettings();
                if (gsAsset != null)
                {
                    EditorUtility.SetDirty(gsAsset);
                }
                AssetDatabase.SaveAssets();
                Debug.Log("[RecompCrushCorp] Assigned GraphicsSettings.defaultRenderPipeline=" + fallbackRp.name);
            }

            var targets = new HashSet<UnityEngine.Object>();
            UnityEngine.Object graphicsSettings = GraphicsSettings.GetGraphicsSettings();
            if (graphicsSettings != null) targets.Add(graphicsSettings);
            if (GraphicsSettings.defaultRenderPipeline != null) targets.Add(GraphicsSettings.defaultRenderPipeline);
            if (QualitySettings.renderPipeline != null) targets.Add(QualitySettings.renderPipeline);

            for (int q = 0; q < QualitySettings.names.Length; q++)
            {
                RenderPipelineAsset rp = QualitySettings.GetRenderPipelineAssetAt(q);
                if (rp != null) targets.Add(rp);
            }

            TryAddGlobalRenderPipelineSettings(targets);

            UnityEngine.Object postProcessDataAsset = AssetDatabase.LoadAssetAtPath<UnityEngine.Object>(
                "Packages/com.unity.render-pipelines.universal/Runtime/Data/PostProcessData.asset");

            foreach (string guid in AssetDatabase.FindAssets("t:ScriptableObject", new[] { "Assets" }))
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                UnityEngine.Object asset = AssetDatabase.LoadAssetAtPath<ScriptableObject>(path);
                if (asset == null)
                {
                    continue;
                }

                string fullName = asset.GetType().FullName ?? string.Empty;
                if (fullName.StartsWith("UnityEngine.Rendering.", StringComparison.Ordinal) ||
                    fullName.IndexOf("LatticeFeature", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    targets.Add(asset);
                    if (postProcessDataAsset == null && fullName.EndsWith("PostProcessData", StringComparison.Ordinal))
                    {
                        postProcessDataAsset = asset;
                    }
                }
            }

            MethodInfo reloadMethod = FindResourceReloaderMethod();
            int repairedRefs = 0;
            int dirtyTargets = 0;

            foreach (UnityEngine.Object target in targets)
            {
                if (target == null)
                {
                    continue;
                }

                if (reloadMethod != null)
                {
                    try
                    {
                        reloadMethod.Invoke(null, new object[] { target, "Packages/com.unity.render-pipelines.universal" });
                    }
                    catch
                    {
                    }
                }

                int fixedOnTarget = RepairUrpSerializedShaders(target, postProcessDataAsset);
                fixedOnTarget += DisableBrokenLatticeFeatures(target);
                if (fixedOnTarget > 0)
                {
                    EditorUtility.SetDirty(target);
                    dirtyTargets++;
                    repairedRefs += fixedOnTarget;
                }
            }

            if (dirtyTargets > 0)
            {
                AssetDatabase.SaveAssets();
            }

            Debug.Log("[RecompCrushCorp] URP resource repair: targets=" + targets.Count +
                      ", dirtyTargets=" + dirtyTargets +
                      ", repairedRefs=" + repairedRefs);
        }

        private static void EnsureInputSystemEnabled()
        {
            UnityEngine.Object[] assets = AssetDatabase.LoadAllAssetsAtPath("ProjectSettings/ProjectSettings.asset");
            if (assets == null || assets.Length == 0 || assets[0] == null)
            {
                Debug.LogWarning("[RecompCrushCorp] Could not load ProjectSettings/ProjectSettings.asset to verify input handler.");
                return;
            }

            var serialized = new SerializedObject(assets[0]);
            bool dirty = false;
            int activeHandlerBefore = -1;
            int activeHandlerAfter = -1;

            SerializedProperty activeProp = serialized.FindProperty("activeInputHandler");
            if (activeProp != null)
            {
                activeHandlerBefore = activeProp.intValue;
                if (activeProp.intValue != 2)
                {
                    activeProp.intValue = 2;
                    dirty = true;
                }
                activeHandlerAfter = activeProp.intValue;
            }

            SerializedProperty nativeProp = serialized.FindProperty("enableNativePlatformBackendsForNewInputSystem");
            if (nativeProp != null)
            {
                if (nativeProp.propertyType == SerializedPropertyType.Boolean && !nativeProp.boolValue)
                {
                    nativeProp.boolValue = true;
                    dirty = true;
                }
                else if (nativeProp.propertyType == SerializedPropertyType.Integer && nativeProp.intValue != 1)
                {
                    nativeProp.intValue = 1;
                    dirty = true;
                }
            }

            SerializedProperty disableOldProp = serialized.FindProperty("disableOldInputManagerSupport");
            if (disableOldProp != null)
            {
                if (disableOldProp.propertyType == SerializedPropertyType.Boolean && disableOldProp.boolValue)
                {
                    disableOldProp.boolValue = false;
                    dirty = true;
                }
                else if (disableOldProp.propertyType == SerializedPropertyType.Integer && disableOldProp.intValue != 0)
                {
                    disableOldProp.intValue = 0;
                    dirty = true;
                }
            }

            if (dirty)
            {
                serialized.ApplyModifiedPropertiesWithoutUndo();
                EditorUtility.SetDirty(assets[0]);
                AssetDatabase.SaveAssets();
            }

            Debug.Log("[RecompCrushCorp] PlayerSettings input handler verified: activeInputHandler=" +
                      activeHandlerBefore + "->" + activeHandlerAfter +
                      ", nativePropFound=" + (nativeProp != null) +
                      ", disableOldPropFound=" + (disableOldProp != null) +
                      ", dirty=" + dirty);
        }

        private static int DisableBrokenLatticeFeatures(UnityEngine.Object target)
        {
            if (target == null)
            {
                return 0;
            }

            string selfType = target.GetType().FullName ?? string.Empty;
            if (selfType.IndexOf("LatticeFeature", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                var selfSer = new SerializedObject(target);
                SerializedProperty selfActive = selfSer.FindProperty("m_Active");
                if (selfActive != null && selfActive.boolValue)
                {
                    selfActive.boolValue = false;
                    selfSer.ApplyModifiedPropertiesWithoutUndo();
                    EditorUtility.SetDirty(target);
                    Debug.Log("[RecompCrushCorp] Disabled standalone broken LatticeFeature " + target.name + ".");
                    return 1;
                }
            }

            var serialized = new SerializedObject(target);
            SerializedProperty features = serialized.FindProperty("m_RendererFeatures");
            if (features == null || !features.isArray)
            {
                return 0;
            }

            int disabled = 0;
            for (int i = 0; i < features.arraySize; i++)
            {
                UnityEngine.Object featureObj = features.GetArrayElementAtIndex(i).objectReferenceValue;
                if (featureObj == null)
                {
                    continue;
                }

                string typeName = featureObj.GetType().FullName ?? string.Empty;
                if (typeName.IndexOf("LatticeFeature", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    continue;
                }

                var featureSer = new SerializedObject(featureObj);
                SerializedProperty activeProp = featureSer.FindProperty("m_Active");
                if (activeProp != null && activeProp.boolValue)
                {
                    activeProp.boolValue = false;
                    featureSer.ApplyModifiedPropertiesWithoutUndo();
                    EditorUtility.SetDirty(featureObj);
                    disabled++;
                    Debug.Log("[RecompCrushCorp] Disabled broken LatticeFeature on " + target.name + " (prevents 0-kernel ComputeShader exception).");
                }
            }

            return disabled;
        }

        private static void OptimizeUrpQualitySettings()
        {
            bool isAndroid = EditorUserBuildSettings.activeBuildTarget == BuildTarget.Android;
            int[] shadowResByTier = isAndroid
                ? new[] { 512, 512, 1024, 1024, 1024, 1024 }
                : new[] { 512, 1024, 1024, 2048, 2048, 2048 };
            int[] cascadesByTier = isAndroid
                ? new[] { 1, 1, 1, 2, 2, 2 }
                : new[] { 1, 1, 2, 2, 2, 4 };
            float[] shadowDistByTier = isAndroid
                ? new[] { 60f, 80f, 110f, 140f, 180f, 220f }
                : new[] { 80f, 120f, 160f, 240f, 320f, 450f };
            float[] renderScaleByTier = isAndroid
                ? new[] { 0.65f, 0.75f, 0.80f, 0.85f, 0.90f, 1.0f }
                : new[] { 0.75f, 0.80f, 0.85f, 0.95f, 1.0f, 1.0f };
            int[] msaaByTier = isAndroid
                ? new[] { 1, 1, 1, 1, 1, 2 }
                : new[] { 1, 1, 1, 1, 2, 2 };
            bool[] hdrByTier = isAndroid
                ? new[] { false, false, false, false, false, false }
                : new[] { false, false, false, false, true, true };
            int[] addLightsByTier = new[] { 2, 2, 4, 4, 6, 8 };

            int tunedPipelines = 0;
            int levelCount = QualitySettings.names != null ? QualitySettings.names.Length : 0;
            for (int q = 0; q < levelCount; q++)
            {
                RenderPipelineAsset rp = QualitySettings.GetRenderPipelineAssetAt(q);
                if (rp == null)
                {
                    continue;
                }

                int tier = Mathf.Clamp(q, 0, shadowResByTier.Length - 1);
                var ser = new SerializedObject(rp);
                bool dirty = false;

                dirty |= SetIntProp(ser, "m_MainLightShadowmapResolution", shadowResByTier[tier]);
                dirty |= SetIntProp(ser, "m_AdditionalLightsShadowmapResolution", 512);
                dirty |= SetIntProp(ser, "m_ShadowCascadeCount", cascadesByTier[tier]);
                dirty |= SetFloatProp(ser, "m_ShadowDistance", shadowDistByTier[tier]);
                dirty |= SetFloatProp(ser, "m_RenderScale", renderScaleByTier[tier]);
                dirty |= SetIntProp(ser, "m_MSAA", msaaByTier[tier]);
                dirty |= SetBoolProp(ser, "m_SupportsHDR", hdrByTier[tier]);
                dirty |= SetIntProp(ser, "m_AdditionalLightsPerObjectLimit", addLightsByTier[tier]);
                dirty |= SetBoolProp(ser, "m_UseSRPBatcher", true);

                if (dirty)
                {
                    ser.ApplyModifiedPropertiesWithoutUndo();
                    EditorUtility.SetDirty(rp);
                    tunedPipelines++;
                }
            }

            UnityEngine.Object[] qualityAssets = AssetDatabase.LoadAllAssetsAtPath("ProjectSettings/QualitySettings.asset");
            int tunedLevels = 0;
            if (qualityAssets != null && qualityAssets.Length > 0 && qualityAssets[0] != null)
            {
                var qSer = new SerializedObject(qualityAssets[0]);
                bool qDirty = false;
                int targetDefaultLevel = isAndroid ? 1 : 2;
                SerializedProperty curProp = qSer.FindProperty("m_CurrentQuality");
                if (curProp != null && levelCount > targetDefaultLevel && curProp.intValue != targetDefaultLevel)
                {
                    curProp.intValue = targetDefaultLevel;
                    qDirty = true;
                }

                SerializedProperty perPlatform = qSer.FindProperty("m_PerPlatformDefaultQuality");
                if (perPlatform != null && perPlatform.isArray)
                {
                    for (int i = 0; i < perPlatform.arraySize; i++)
                    {
                        SerializedProperty entry = perPlatform.GetArrayElementAtIndex(i);
                        SerializedProperty keyProp = entry.FindPropertyRelative("first");
                        SerializedProperty valProp = entry.FindPropertyRelative("second");
                        if (keyProp != null && valProp != null &&
                            (string.Equals(keyProp.stringValue, "Standalone", StringComparison.OrdinalIgnoreCase) ||
                             string.Equals(keyProp.stringValue, "Android", StringComparison.OrdinalIgnoreCase)))
                        {
                            int platLevel = string.Equals(keyProp.stringValue, "Android", StringComparison.OrdinalIgnoreCase) ? 1 : 2;
                            if (levelCount > platLevel && valProp.intValue != platLevel)
                            {
                                valProp.intValue = platLevel;
                                qDirty = true;
                            }
                        }
                    }
                }

                if (levelCount > targetDefaultLevel && QualitySettings.GetQualityLevel() != targetDefaultLevel)
                {
                    QualitySettings.SetQualityLevel(targetDefaultLevel, false);
                }

                SerializedProperty levels = qSer.FindProperty("m_QualitySettings");
                if (levels != null && levels.isArray)
                {
                    for (int i = 0; i < levels.arraySize; i++)
                    {
                        SerializedProperty lvl = levels.GetArrayElementAtIndex(i);
                        qDirty |= SetIntProp(lvl, "vSyncCount", 0);
                        qDirty |= SetBoolProp(lvl, "softParticles", false);
                        qDirty |= SetBoolProp(lvl, "realtimeReflectionProbes", false);
                        qDirty |= SetIntProp(lvl, "anisotropicTextures", 1);
                        float targetLod = i <= 1 ? 0.8f : (i == 2 ? 1.0f : 1.2f);
                        qDirty |= SetFloatProp(lvl, "lodBias", targetLod);
                        int mipLimit = (isAndroid || i <= 1) ? 1 : 0;
                        qDirty |= SetIntProp(lvl, "globalTextureMipmapLimit", mipLimit);
                        tunedLevels++;
                    }
                }

                if (qDirty)
                {
                    qSer.ApplyModifiedPropertiesWithoutUndo();
                    EditorUtility.SetDirty(qualityAssets[0]);
                }
            }

            if (tunedPipelines > 0 || tunedLevels > 0)
            {
                AssetDatabase.SaveAssets();
            }

            Debug.Log("[RecompCrushCorp] Optimized URP & QualitySettings: pipelines=" + tunedPipelines +
                      ", qualityLevels=" + tunedLevels +
                      ", defaultTier=" + (isAndroid ? 1 : 2));
        }

        private static bool SetIntProp(SerializedObject ser, string name, int value)
        {
            SerializedProperty prop = ser.FindProperty(name);
            if (prop != null &&
                (prop.propertyType == SerializedPropertyType.Integer || prop.propertyType == SerializedPropertyType.Enum) &&
                prop.intValue != value)
            {
                prop.intValue = value;
                return true;
            }
            return false;
        }

        private static bool SetIntProp(SerializedProperty parent, string name, int value)
        {
            SerializedProperty prop = parent.FindPropertyRelative(name);
            if (prop != null &&
                (prop.propertyType == SerializedPropertyType.Integer || prop.propertyType == SerializedPropertyType.Enum) &&
                prop.intValue != value)
            {
                prop.intValue = value;
                return true;
            }
            return false;
        }

        private static bool SetFloatProp(SerializedObject ser, string name, float value)
        {
            SerializedProperty prop = ser.FindProperty(name);
            if (prop != null && prop.propertyType == SerializedPropertyType.Float && Math.Abs(prop.floatValue - value) > 0.001f)
            {
                prop.floatValue = value;
                return true;
            }
            return false;
        }

        private static bool SetFloatProp(SerializedProperty parent, string name, float value)
        {
            SerializedProperty prop = parent.FindPropertyRelative(name);
            if (prop != null && prop.propertyType == SerializedPropertyType.Float && Math.Abs(prop.floatValue - value) > 0.001f)
            {
                prop.floatValue = value;
                return true;
            }
            return false;
        }

        private static bool SetBoolProp(SerializedObject ser, string name, bool value)
        {
            SerializedProperty prop = ser.FindProperty(name);
            if (prop != null && prop.propertyType == SerializedPropertyType.Boolean && prop.boolValue != value)
            {
                prop.boolValue = value;
                return true;
            }
            return false;
        }

        private static bool SetBoolProp(SerializedProperty parent, string name, bool value)
        {
            SerializedProperty prop = parent.FindPropertyRelative(name);
            if (prop != null && prop.propertyType == SerializedPropertyType.Boolean && prop.boolValue != value)
            {
                prop.boolValue = value;
                return true;
            }
            return false;
        }

        private static void TryAddGlobalRenderPipelineSettings(HashSet<UnityEngine.Object> targets)
        {
            try
            {
                Type urpType = Type.GetType("UnityEngine.Rendering.Universal.UniversalRenderPipeline, Unity.RenderPipelines.Universal.Runtime");
                if (urpType == null)
                {
                    return;
                }

                foreach (MethodInfo method in typeof(GraphicsSettings).GetMethods(BindingFlags.Public | BindingFlags.Static))
                {
                    if (method.Name == "GetSettingsForRenderPipeline" &&
                        method.IsGenericMethodDefinition &&
                        method.GetParameters().Length == 0)
                    {
                        MethodInfo generic = method.MakeGenericMethod(urpType);
                        var globalSettings = generic.Invoke(null, null) as UnityEngine.Object;
                        if (globalSettings != null)
                        {
                            targets.Add(globalSettings);
                        }
                        break;
                    }
                }
            }
            catch
            {
            }
        }

        private static MethodInfo FindResourceReloaderMethod()
        {
            Type reloaderType = Type.GetType("UnityEngine.Rendering.ResourceReloader, Unity.RenderPipelines.Core.Runtime");
            if (reloaderType == null)
            {
                return null;
            }

            return reloaderType.GetMethod(
                "ReloadAllNullIn",
                BindingFlags.Public | BindingFlags.Static,
                null,
                new[] { typeof(object), typeof(string) },
                null);
        }

        private static int RepairUrpSerializedShaders(UnityEngine.Object target, UnityEngine.Object postProcessDataAsset)
        {
            (string Key, string[] Shaders)[] fieldShaderMap = new[]
            {
                ("uberPost", new[] { "Hidden/Universal Render Pipeline/UberPost" }),
                ("lutBuilderLdr", new[] { "Hidden/Universal Render Pipeline/LutBuilderLdr" }),
                ("lutBuilderHdr", new[] { "Hidden/Universal Render Pipeline/LutBuilderHdr" }),
                ("bloom", new[] { "Hidden/Universal Render Pipeline/Bloom" }),
                ("finalPost", new[] { "Hidden/Universal Render Pipeline/FinalPost" }),
                ("bokehDepthOfField", new[] { "Hidden/Universal Render Pipeline/BokehDepthOfField" }),
                ("gaussianDepthOfField", new[] { "Hidden/Universal Render Pipeline/GaussianDepthOfField" }),
                ("paniniProjection", new[] { "Hidden/Universal Render Pipeline/PaniniProjection" }),
                ("stopNan", new[] { "Hidden/Universal Render Pipeline/StopNaN" }),
                ("subpixelMorphologicalAntialiasing", new[] { "Hidden/Universal Render Pipeline/SubpixelMorphologicalAntialiasing" }),
                ("temporalAntialiasing", new[] { "Hidden/Universal Render Pipeline/TemporalAA" }),
                ("temporalAA", new[] { "Hidden/Universal Render Pipeline/TemporalAA" }),
                ("taa", new[] { "Hidden/Universal Render Pipeline/TemporalAA" }),
                ("motionBlur", new[] { "Hidden/Universal Render Pipeline/CameraMotionBlur", "Hidden/Universal Render Pipeline/MotionBlur" }),
                ("scalingSetup", new[] { "Hidden/Universal Render Pipeline/Scaling Setup" }),
                ("easu", new[] { "Hidden/Universal Render Pipeline/Edge Adaptive Spatial Upsampling" }),
                ("lensFlareDataDriven", new[] { "Hidden/Universal Render Pipeline/LensFlareDataDriven" }),
                ("lensFlareScreenSpace", new[] { "Hidden/Universal Render Pipeline/ScreenSpaceLensFlare" }),
                ("screenSpaceLensFlare", new[] { "Hidden/Universal Render Pipeline/ScreenSpaceLensFlare" }),
                ("copyDepth", new[] { "Hidden/Universal Render Pipeline/CopyDepth" }),
                ("copyColor", new[] { "Hidden/Universal Render Pipeline/Sampling" }),
                ("sampling", new[] { "Hidden/Universal Render Pipeline/Sampling" }),
                ("blitHDROverlay", new[] { "Hidden/Universal/BlitHDROverlay" }),
                ("coreBlitColorAndDepth", new[] { "Hidden/Universal/CoreBlitColorAndDepth" }),
                ("coreBlit", new[] { "Hidden/Universal/CoreBlit" }),
                ("fallbackError", new[] { "Hidden/Universal Render Pipeline/FallbackError", "Hidden/Core/FallbackError" }),
            };

            var serialized = new SerializedObject(target);
            SerializedProperty it = serialized.GetIterator();
            int fixedCount = 0;
            bool enterChildren = true;

            while (it.Next(enterChildren))
            {
                enterChildren = it.depth <= 8;
                if (it.propertyType != SerializedPropertyType.ObjectReference)
                {
                    continue;
                }

                if (postProcessDataAsset != null &&
                    it.name.IndexOf("postProcessData", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    if (it.objectReferenceValue != postProcessDataAsset)
                    {
                        it.objectReferenceValue = postProcessDataAsset;
                        fixedCount++;
                    }
                    continue;
                }

                bool isNullOrError = it.objectReferenceValue == null ||
                                     (it.objectReferenceValue is Shader s &&
                                      string.Equals(s.name, ErrorShaderName, StringComparison.Ordinal));
                if (!isNullOrError)
                {
                    continue;
                }

                if (it.type.IndexOf("Shader", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    continue;
                }

                foreach ((string key, string[] candidates) in fieldShaderMap)
                {
                    if (it.name.IndexOf(key, StringComparison.OrdinalIgnoreCase) < 0)
                    {
                        continue;
                    }

                    Shader replacement = null;
                    foreach (string shaderName in candidates)
                    {
                        Shader candidate = Shader.Find(shaderName);
                        if (candidate != null && !string.Equals(candidate.name, ErrorShaderName, StringComparison.Ordinal))
                        {
                            replacement = candidate;
                            break;
                        }
                    }

                    if (replacement != null)
                    {
                        it.objectReferenceValue = replacement;
                        fixedCount++;
                    }
                    break;
                }
            }

            if (fixedCount > 0)
            {
                serialized.ApplyModifiedPropertiesWithoutUndo();
            }

            return fixedCount;
        }

        private static void EnsureAlwaysIncludedShaders()
        {
            string[] requiredShaderNames = new[]
            {
                "Hidden/VideoDecode",
                "Hidden/VideoComposite",
                "Hidden/Universal Render Pipeline/UberPost",
                "Hidden/Universal Render Pipeline/LutBuilderLdr",
                "Hidden/Universal Render Pipeline/LutBuilderHdr",
                "Hidden/Universal Render Pipeline/Bloom",
                "Hidden/Universal Render Pipeline/FinalPost",
                "Hidden/Universal Render Pipeline/StopNaN",
                "Hidden/Universal Render Pipeline/SubpixelMorphologicalAntialiasing",
                "Hidden/Universal Render Pipeline/TemporalAA",
                "Hidden/Universal Render Pipeline/BokehDepthOfField",
                "Hidden/Universal Render Pipeline/GaussianDepthOfField",
                "Hidden/Universal Render Pipeline/PaniniProjection",
                "Hidden/Universal Render Pipeline/Scaling Setup",
                "Hidden/Universal Render Pipeline/Edge Adaptive Spatial Upsampling",
                "Hidden/Universal Render Pipeline/LensFlareDataDriven",
                "Hidden/Universal Render Pipeline/ScreenSpaceLensFlare",
                "Hidden/Universal Render Pipeline/CameraMotionVectors",
                "Hidden/Universal Render Pipeline/CopyDepth",
                "Hidden/Universal Render Pipeline/Sampling",
                "Hidden/Universal/CoreBlit",
                "Hidden/Universal/CoreBlitColorAndDepth",
                "Hidden/Universal/BlitHDROverlay",
                "Hidden/Universal Render Pipeline/FallbackError",
                "Hidden/TerrainEngine/Details/UniversalPipeline/BillboardWavingDoublePass",
                "Hidden/TerrainEngine/Details/UniversalPipeline/WavingDoublePass",
                "Hidden/TerrainEngine/Details/UniversalPipeline/Vertexlit",
                "Sprites/Default",
                "UI/Default",
                "Skybox/Procedural",
                SkyboxShaderName,
                "TextMeshPro/Distance Field",
                "TextMeshPro/Mobile/Distance Field",
                "Hidden/TextCore/Distance Field SSD"
            };

            UnityEngine.Object settings = GraphicsSettings.GetGraphicsSettings();
            if (settings == null)
            {
                return;
            }

            var serialized = new SerializedObject(settings);
            SerializedProperty prop = serialized.FindProperty("m_AlwaysIncludedShaders");
            if (prop == null)
            {
                return;
            }

            int removed = 0;
            for (int i = prop.arraySize - 1; i >= 0; i--)
            {
                Shader s = prop.GetArrayElementAtIndex(i).objectReferenceValue as Shader;
                if (s != null && s.name.IndexOf("lilToon", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    prop.DeleteArrayElementAtIndex(i);
                    removed++;
                }
            }

            var existing = new HashSet<Shader>();
            for (int i = 0; i < prop.arraySize; i++)
            {
                Shader s = prop.GetArrayElementAtIndex(i).objectReferenceValue as Shader;
                if (s != null)
                {
                    existing.Add(s);
                }
            }

            int added = 0;
            foreach (string shaderName in requiredShaderNames)
            {
                Shader found = Shader.Find(shaderName);
                if (found != null && !existing.Contains(found))
                {
                    int idx = prop.arraySize;
                    prop.InsertArrayElementAtIndex(idx);
                    prop.GetArrayElementAtIndex(idx).objectReferenceValue = found;
                    existing.Add(found);
                    added++;
                }
            }

            if (added > 0 || removed > 0)
            {
                serialized.ApplyModifiedPropertiesWithoutUndo();
                AssetDatabase.SaveAssets();
                Debug.Log("[RecompCrushCorp] Updated GraphicsSettings m_AlwaysIncludedShaders: added=" + added + ", removedLilToon=" + removed + ".");
            }
        }

        private static void RepairTmpFontMaterials(Shader tmpSdfShader)
        {
            if (tmpSdfShader == null)
            {
                return;
            }

            int fixedCount = 0;
            foreach (string guid in AssetDatabase.FindAssets("t:ScriptableObject", new[] { "Assets" }))
            {
                string path = AssetDatabase.GUIDToAssetPath(guid);
                UnityEngine.Object mainAsset = AssetDatabase.LoadAssetAtPath<ScriptableObject>(path);
                if (mainAsset == null || mainAsset.GetType().FullName != "TMPro.TMP_FontAsset")
                {
                    continue;
                }

                foreach (UnityEngine.Object sub in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    if (sub is Material subMat && (subMat.shader == null || !subMat.HasProperty("_Stencil")))
                    {
                        subMat.shader = tmpSdfShader;
                        EditorUtility.SetDirty(subMat);
                        EditorUtility.SetDirty(mainAsset);
                        fixedCount++;
                    }
                }
            }

            if (fixedCount > 0)
            {
                AssetDatabase.SaveAssets();
                Debug.Log("[RecompCrushCorp] Repaired " + fixedCount + " TMP_FontAsset material(s).");
            }
        }

        private static void EnsureDialogueSpriteSetsInResources()
        {
            const string resSpriteSetDir = "Assets/Resources/dialogue/spritesets";
            if (!AssetDatabase.IsValidFolder("Assets/Resources"))
            {
                AssetDatabase.CreateFolder("Assets", "Resources");
            }
            if (!AssetDatabase.IsValidFolder("Assets/Resources/dialogue"))
            {
                AssetDatabase.CreateFolder("Assets/Resources", "dialogue");
            }
            if (!AssetDatabase.IsValidFolder(resSpriteSetDir))
            {
                AssetDatabase.CreateFolder("Assets/Resources/dialogue", "spritesets");
            }

            int copied = 0;
            string projectRoot = Directory.GetParent(Application.dataPath).FullName.Replace('\\', '/').TrimEnd('/');
            string[] existingAssets = Directory.GetFiles(Path.Combine(projectRoot, "Assets"), "SpriteSet_*.asset", SearchOption.AllDirectories);
            foreach (string fullPath in existingAssets)
            {
                string norm = fullPath.Replace('\\', '/');
                if (norm.IndexOf("/Resources/dialogue/spritesets/", StringComparison.OrdinalIgnoreCase) >= 0)
                {
                    continue;
                }
                string fileName = Path.GetFileName(norm);
                string relSrc = norm.Substring(projectRoot.Length + 1);
                string relDst = resSpriteSetDir + "/" + fileName;
                if (!File.Exists(Path.Combine(projectRoot, relDst)))
                {
                    if (AssetDatabase.CopyAsset(relSrc, relDst))
                    {
                        copied++;
                    }
                }
            }

            string emiDest = resSpriteSetDir + "/SpriteSet_Emi.asset";
            if (!File.Exists(Path.Combine(projectRoot, emiDest)))
            {
                Type setType = Type.GetType("PerfectOrder.Main.NPC.DialogueSpriteSet_SO, Assembly-CSharp");
                if (setType != null && CreateSynthesizedEmiSpriteSet(setType, emiDest))
                {
                    copied++;
                }
            }

            if (copied > 0)
            {
                AssetDatabase.SaveAssets();
                AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
                Debug.Log("[RecompCrushCorp] Ensured " + copied + " DialogueSpriteSet asset(s) under Resources.");
            }
        }

        private static bool CreateSynthesizedEmiSpriteSet(Type setType, string assetPath)
        {
            Sprite FindSpriteByName(string name)
            {
                foreach (string guid in AssetDatabase.FindAssets(name + " t:Sprite", new[] { "Assets" }))
                {
                    string p = AssetDatabase.GUIDToAssetPath(guid);
                    if (Path.GetFileNameWithoutExtension(p).Equals(name, StringComparison.OrdinalIgnoreCase))
                    {
                        Sprite sp = AssetDatabase.LoadAssetAtPath<Sprite>(p);
                        if (sp != null) return sp;
                    }
                }
                return null;
            }

            Sprite smugOpen = FindSpriteByName("Emi_Sprite_Smug_Open") ?? FindSpriteByName("Emi_Sprites");
            Sprite smugPartial = FindSpriteByName("Emi_Sprite_Smug_Partial_Open") ?? smugOpen;
            Sprite smugClosed = FindSpriteByName("Emi_Sprite_Smug_Closed") ?? smugOpen;
            Sprite blink1 = FindSpriteByName("Emi_Sprite_Blink_1") ?? smugOpen;
            Sprite blink2 = FindSpriteByName("Emi_Sprite_Blink_2") ?? blink1;
            Sprite blink3 = FindSpriteByName("Emi_Sprite_Blink_3") ?? blink2;
            if (smugOpen == null)
            {
                return false;
            }

            ScriptableObject so = ScriptableObject.CreateInstance(setType);
            var flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
            setType.GetField("characterName", flags)?.SetValue(so, "Emi");

            FieldInfo portraitsField = setType.GetField("portraits", flags);
            if (portraitsField != null && portraitsField.FieldType.IsArray)
            {
                Type elemType = portraitsField.FieldType.GetElementType();
                object MakePortrait(Sprite[] open, Sprite[] partial, Sprite[] closed)
                {
                    object entry = Activator.CreateInstance(elemType);
                    elemType.GetField("sprite", flags)?.SetValue(entry, open);
                    elemType.GetField("partialBlinks", flags)?.SetValue(entry, partial);
                    elemType.GetField("blinkSprites", flags)?.SetValue(entry, closed);
                    elemType.GetField("rect", flags)?.SetValue(entry, new Rect(0f, 0f, 0f, 0f));
                    elemType.GetField("yapSpeed", flags)?.SetValue(entry, 0.08f);
                    return entry;
                }

                Array arr = Array.CreateInstance(elemType, 8);
                arr.SetValue(MakePortrait(new[] { smugOpen }, new[] { smugPartial }, new[] { smugClosed }), 0);
                arr.SetValue(MakePortrait(new[] { blink1 }, new[] { blink2 }, new[] { blink3 }), 1);
                for (int p = 2; p < 8; p++)
                {
                    arr.SetValue(MakePortrait(new[] { smugOpen }, new[] { smugPartial }, new[] { smugClosed }), p);
                }
                portraitsField.SetValue(so, arr);
            }

            AssetDatabase.CreateAsset(so, assetPath);
            EditorUtility.SetDirty(so);
            Debug.Log("[RecompCrushCorp] Synthesized missing SpriteSet_Emi at " + assetPath);
            return true;
        }

        private static Type FindEditorType(string fullName)
        {
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = asm.GetType(fullName, false);
                if (t != null)
                {
                    return t;
                }
            }
            return null;
        }

        private static void EnsureLilToonConfiguredForUrp()
        {
            Shader before = Shader.Find("lilToon");
            bool beforeSupported = before != null && before.isSupported;

            string currentRpFile = null;
            string[] candidates =
            {
                "Packages/jp.lilxyzw.liltoon/Editor/CurrentRP.txt",
                "Assets/lilToon/Editor/CurrentRP.txt"
            };
            foreach (string candidate in candidates)
            {
                if (File.Exists(candidate))
                {
                    currentRpFile = candidate;
                    break;
                }
            }

            string rpText = currentRpFile != null ? File.ReadAllText(currentRpFile) : string.Empty;
            bool fileNeedsUrp = !string.IsNullOrEmpty(rpText) &&
                                !rpText.TrimStart().StartsWith("URP", StringComparison.OrdinalIgnoreCase);

            if (beforeSupported && !fileNeedsUrp)
            {
                return;
            }

            Type rpReaderType = FindEditorType("lilToon.lilRenderPipelineReader");
            Type settingType = FindEditorType("lilToon.lilToonSetting");
            Type startupType = FindEditorType("lilToon.lilStartup");

            string detectedRp = "unknown";
            if (rpReaderType != null)
            {
                MethodInfo getRp = rpReaderType.GetMethod("GetRP", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
                if (getRp != null)
                {
                    try
                    {
                        object rpVal = getRp.Invoke(null, null);
                        detectedRp = rpVal != null ? rpVal.ToString() : "null";
                    }
                    catch
                    {
                    }
                }
            }

            Debug.Log(
                "[RecompCrushCorp] Ensuring lilToon URP shader unpacking (beforeSupported=" +
                beforeSupported + ", detectedRP=" + detectedRp + ", currentRpFile=" + (currentRpFile ?? "none") + ")");

            if (currentRpFile != null && !beforeSupported)
            {
                try
                {
                    File.WriteAllText(currentRpFile, "BRP\r\nDirect3D11\r\n");
                }
                catch (Exception ex)
                {
                    Debug.LogWarning("[RecompCrushCorp] Failed to reset lilToon CurrentRP.txt: " + ex.Message);
                }
            }

            bool invokedApply = false;
            if (settingType != null)
            {
                try
                {
                    object setting = Activator.CreateInstance(settingType);
                    MethodInfo initMethod = settingType.GetMethod("InitializeShaderSetting", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
                    if (initMethod != null)
                    {
                        object[] args = new object[] { setting };
                        initMethod.Invoke(null, args);
                        setting = args[0];
                    }

                    foreach (MethodInfo m in settingType.GetMethods(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
                    {
                        if (m.Name != "ApplyShaderSetting")
                        {
                            continue;
                        }
                        ParameterInfo[] ps = m.GetParameters();
                        if (ps.Length == 2)
                        {
                            m.Invoke(null, new object[] { setting, "RecompCrushCorp URP" });
                            invokedApply = true;
                            break;
                        }
                        if (ps.Length == 1)
                        {
                            m.Invoke(null, new object[] { setting });
                            invokedApply = true;
                            break;
                        }
                    }
                }
                catch (Exception ex)
                {
                    Debug.LogWarning("[RecompCrushCorp] lilToon ApplyShaderSetting reflection failed: " + ex.Message);
                }
            }

            if (!invokedApply && startupType != null)
            {
                MethodInfo startupMethod = startupType.GetMethod("lilStartupMethod", BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static);
                if (startupMethod != null)
                {
                    try
                    {
                        startupMethod.Invoke(null, null);
                    }
                    catch (Exception ex)
                    {
                        Debug.LogWarning("[RecompCrushCorp] lilStartupMethod invocation failed: " + ex.Message);
                    }
                }
            }

            if (Directory.Exists("Packages/jp.lilxyzw.liltoon/Shader"))
            {
                AssetDatabase.ImportAsset("Packages/jp.lilxyzw.liltoon/Shader", ImportAssetOptions.ImportRecursive | ImportAssetOptions.ForceSynchronousImport);
            }
            else if (Directory.Exists("Assets/lilToon/Shader"))
            {
                AssetDatabase.ImportAsset("Assets/lilToon/Shader", ImportAssetOptions.ImportRecursive | ImportAssetOptions.ForceSynchronousImport);
            }
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        }

        private static void OptimizeTextures()
        {
            var spriteTextures = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (string spGuid in AssetDatabase.FindAssets("t:Sprite", new[] { "Assets" }))
            {
                string spPath = AssetDatabase.GUIDToAssetPath(spGuid);
                foreach (string dep in AssetDatabase.GetDependencies(spPath, false))
                {
                    spriteTextures.Add(dep);
                }
            }

            string[] textureGuids = AssetDatabase.FindAssets("t:Texture2D", new[] { "Assets" });
            bool isAndroid = EditorUserBuildSettings.activeBuildTarget == BuildTarget.Android;
            AssetDatabase.StartAssetEditing();
            try
            {
                foreach (string guid in textureGuids)
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    TextureImporter importer = AssetImporter.GetAtPath(path) as TextureImporter;
                    if (importer == null)
                    {
                        continue;
                    }

                    bool isFontAtlas = path.IndexOf("SDF", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                       path.IndexOf("Font", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                       importer.textureType == TextureImporterType.SingleChannel;

                    bool isUiSprite = importer.textureType == TextureImporterType.Sprite ||
                                      spriteTextures.Contains(path) ||
                                      path.IndexOf("Sprite", StringComparison.OrdinalIgnoreCase) >= 0 ||
                                      path.IndexOf("Portrait", StringComparison.OrdinalIgnoreCase) >= 0;

                    bool changed = false;
                    if (isFontAtlas || isUiSprite)
                    {
                        if (importer.streamingMipmaps)
                        {
                            importer.streamingMipmaps = false;
                            changed = true;
                        }
                        if (!isAndroid && isUiSprite)
                        {
                            TextureImporterPlatformSettings uiLinux = importer.GetPlatformTextureSettings("Standalone");
                            if (uiLinux.overridden && uiLinux.maxTextureSize < 4096)
                            {
                                uiLinux.maxTextureSize = 4096;
                                importer.SetPlatformTextureSettings(uiLinux);
                                changed = true;
                            }
                        }
                        if (changed)
                        {
                            EditorUtility.SetDirty(importer);
                            importer.SaveAndReimport();
                        }
                        continue;
                    }

                    if (!importer.streamingMipmaps)
                    {
                        importer.streamingMipmaps = true;
                        changed = true;
                    }

                    if (isAndroid)
                    {
                        TextureImporterPlatformSettings androidSettings = importer.GetPlatformTextureSettings("Android");
                        if (!androidSettings.overridden || androidSettings.maxTextureSize > AndroidMaxTextureSize)
                        {
                            androidSettings.name = "Android";
                            androidSettings.overridden = true;
                            androidSettings.maxTextureSize = AndroidMaxTextureSize;
                            androidSettings.format = TextureImporterFormat.ASTC_6x6;
                            androidSettings.textureCompression = TextureImporterCompression.Compressed;
                            importer.SetPlatformTextureSettings(androidSettings);
                            changed = true;
                        }
                    }
                    else
                    {
                        TextureImporterPlatformSettings linuxSettings = importer.GetPlatformTextureSettings("Standalone");
                        if (!linuxSettings.overridden || linuxSettings.maxTextureSize > LinuxMaxTextureSize)
                        {
                            linuxSettings.name = "Standalone";
                            linuxSettings.overridden = true;
                            linuxSettings.maxTextureSize = LinuxMaxTextureSize;
                            linuxSettings.textureCompression = TextureImporterCompression.Compressed;
                            linuxSettings.crunchedCompression = false;
                            importer.SetPlatformTextureSettings(linuxSettings);
                            changed = true;
                        }
                    }

                    if (changed)
                    {
                        EditorUtility.SetDirty(importer);
                        importer.SaveAndReimport();
                    }
                }
            }
            finally
            {
                AssetDatabase.StopAssetEditing();
            }
        }

        private static void OptimizeAudioClips()
        {
            string[] audioGuids = AssetDatabase.FindAssets("t:AudioClip", new[] { "Assets" });
            AssetDatabase.StartAssetEditing();
            try
            {
                foreach (string guid in audioGuids)
                {
                    string path = AssetDatabase.GUIDToAssetPath(guid);
                    AudioImporter importer = AssetImporter.GetAtPath(path) as AudioImporter;
                    if (importer == null)
                    {
                        continue;
                    }

                    AudioClip clip = AssetDatabase.LoadAssetAtPath<AudioClip>(path);
                    double clipLength = clip != null ? clip.length : 0.0;
                    if (clip != null)
                    {
                        Resources.UnloadAsset(clip);
                    }

                    AudioClipLoadType targetLoadType = clipLength > StreamingAudioThresholdSeconds
                        ? AudioClipLoadType.Streaming
                        : AudioClipLoadType.CompressedInMemory;

                    AudioImporterSampleSettings settings = importer.defaultSampleSettings;
                    if (settings.compressionFormat != AudioCompressionFormat.Vorbis ||
                        Math.Abs(settings.quality - VorbisQuality) > 0.01f ||
                        settings.loadType != targetLoadType)
                    {
                        settings.compressionFormat = AudioCompressionFormat.Vorbis;
                        settings.quality = VorbisQuality;
                        settings.loadType = targetLoadType;
                        importer.defaultSampleSettings = settings;
                        EditorUtility.SetDirty(importer);
                        importer.SaveAndReimport();
                    }
                }
            }
            finally
            {
                AssetDatabase.StopAssetEditing();
            }
        }
    }
}
#endif
