#if UNITY_EDITOR
using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEngine;

namespace RecompCrushCorp.Editor
{
    /// <summary>
    /// Batchmode CLI entrypoints for validating and building Linux64 and Android IL2CPP targets.
    /// </summary>
    public static class CrushBuildCli
    {
        private const string DefaultLinuxOutput = "builds/StandaloneLinux64/CrushCorpRecomp.x86_64";
        private const string DefaultAndroidOutput = "builds/Android/CrushCorpRecomp.apk";

        public static void ValidateProject()
        {
            CrushScriptRemapper.RemapPluginScripts();
            CrushUnityOptimizer.ValidationSummary summary = CrushUnityOptimizer.ValidateProjectAssets();
            if (summary.SceneCount == 0)
            {
                throw new InvalidOperationException("No Unity scenes found in project.");
            }

            if (summary.BrokenMaterialCount > 0)
            {
                throw new InvalidOperationException($"Found {summary.BrokenMaterialCount} materials with missing/error shaders.");
            }
        }

        public static void BuildLinux64()
        {
            CrushScriptRemapper.RemapPluginScripts();
            CrushUnityOptimizer.ApplyLightweightOptimization();
            ValidateProject();
            RunBuild(BuildTarget.StandaloneLinux64, DefaultLinuxOutput);
        }

        public static void BuildAndroid()
        {
            CrushScriptRemapper.RemapPluginScripts();
            PlayerSettings.SetScriptingBackend(UnityEditor.Build.NamedBuildTarget.Android, ScriptingImplementation.IL2CPP);
            PlayerSettings.Android.targetArchitectures = AndroidArchitecture.ARM64;
            CrushUnityOptimizer.ApplyLightweightOptimization();
            ValidateProject();
            RunBuild(BuildTarget.Android, DefaultAndroidOutput);
        }

        private static void RunBuild(BuildTarget target, string outputPath)
        {
            string[] scenes = EditorBuildSettings.scenes
                .Where(s => s.enabled)
                .Select(s => s.path)
                .ToArray();

            if (scenes.Length == 0)
            {
                scenes = AssetDatabase.FindAssets("t:Scene")
                    .Select(AssetDatabase.GUIDToAssetPath)
                    .ToArray();
            }

            string? dir = Path.GetDirectoryName(outputPath);
            if (!string.IsNullOrEmpty(dir))
            {
                Directory.CreateDirectory(dir);
            }

            var options = new BuildPlayerOptions
            {
                scenes = scenes,
                locationPathName = outputPath,
                target = target,
                options = BuildOptions.CompressWithLz4
            };

            CrushUnityOptimizer.ReleaseEditorMemory();
            BuildReport report = BuildPipeline.BuildPlayer(options);
            if (report.summary.result != BuildResult.Succeeded)
            {
                throw new InvalidOperationException(
                    $"Unity build for {target} failed with result {report.summary.result} " +
                    $"({report.summary.totalErrors} errors).");
            }

            Debug.Log($"[RecompCrushCorp] Build succeeded for {target}: {outputPath} ({report.summary.totalSize} bytes).");
        }
    }
}
#endif
