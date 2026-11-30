#if UNITY_EDITOR
using System;
using UnityEditor;
using UnityEngine;

namespace RecompCrushCorp.Editor
{
    /// <summary>
    /// Applies lightweight texture/audio compression presets, repairs missing/dummy
    /// shaders, and validates materials, characters, and environment assets inside Unity Editor.
    /// </summary>
    public static class CrushUnityOptimizer
    {
        private const int LinuxMaxTextureSize = 2048;
        private const int AndroidMaxTextureSize = 1024;
        private const float VorbisQuality = 0.6f;
        private const double StreamingAudioThresholdSeconds = 5.0;
        private const string ErrorShaderName = "Hidden/InternalErrorShader";
        private const string DummyShaderPrefix = "Hidden/";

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
            Shader lilToonShader = Shader.Find("lilToon");
            Shader urpLitShader = Shader.Find("Universal Render Pipeline/Lit");
            Shader urpUnlitShader = Shader.Find("Universal Render Pipeline/Unlit");
            Shader tmpSdfShader = Shader.Find("TextMeshPro/Distance Field");

            string[] materialGuids = AssetDatabase.FindAssets("t:Material");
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

                bool needsRepair = mat.shader == null ||
                                   string.Equals(mat.shader.name, ErrorShaderName, StringComparison.Ordinal);

                if (needsRepair)
                {
                    Shader fallback = ChooseFallbackShader(mat, lilToonShader, urpLitShader, urpUnlitShader, tmpSdfShader);
                    if (fallback != null)
                    {
                        mat.shader = fallback;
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
                         mat.shader.name.IndexOf("VFX", StringComparison.OrdinalIgnoreCase) < 0)
                {
                    dummyShaders++;
                    Debug.LogWarning("[RecompCrushCorp] Hidden/dummy shader '" + mat.shader.name + "' on " + path);
                }

                scanned++;
                if (scanned % 150 == 0)
                {
                    EditorUtility.UnloadUnusedAssetsImmediate(true);
                }
            }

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

        private static Shader ChooseFallbackShader(
            Material mat,
            Shader lilToonShader,
            Shader urpLitShader,
            Shader urpUnlitShader,
            Shader tmpSdfShader)
        {
            if (mat.HasProperty("_lilToonVersion") || mat.HasProperty("_ShadowBorder"))
            {
                if (lilToonShader != null)
                {
                    return lilToonShader;
                }
            }

            if (mat.HasProperty("_FaceColor") && mat.HasProperty("_OutlineWidth") && tmpSdfShader != null)
            {
                return tmpSdfShader;
            }

            if (urpLitShader != null)
            {
                return urpLitShader;
            }

            return urpUnlitShader;
        }

        private static void OptimizeTextures()
        {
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

                    bool changed = false;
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
