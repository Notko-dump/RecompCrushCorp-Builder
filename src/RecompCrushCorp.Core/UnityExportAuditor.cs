using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace RecompCrushCorp.Core;

public sealed record UnityExportAuditReport(
    string ExportDirectory,
    bool HasProjectSettings,
    bool HasPackagesManifest,
    IReadOnlyList<string> MissingCoreProjectSettings,
    IReadOnlyList<string> Scenes,
    int MaterialCount,
    int ShaderCount,
    int DummyShaderCount,
    int MeshCount,
    int TextureCount,
    int AnimationClipCount,
    int AnimatorControllerCount,
    int AudioClipCount,
    IReadOnlyList<string> DetectedShaderFamilies,
    bool HasCharacterShadersAndAnimation,
    bool HasEnvironmentRenderingAssets);

/// <summary>
/// Audits an AssetRipper-exported Unity project for completeness across
/// scenes, rendering shaders, materials, character animations, and ProjectSettings.
/// </summary>
public static class UnityExportAuditor
{
    private const string ExportedProjectSubdir = "ExportedProject";
    private const string AssetsDirName = "Assets";
    private const string ProjectSettingsDirName = "ProjectSettings";
    private const string PackagesDirName = "Packages";
    private const string ManifestFileName = "manifest.json";
    private const string DummyShaderMarker = "DummyShaderTextExporter";

    private static readonly string[] RequiredProjectSettings =
    [
        "GraphicsSettings.asset",
        "QualitySettings.asset",
        "DynamicsManager.asset",
        "InputManager.asset",
        "TagManager.asset"
    ];

    private static readonly string[] TrackedShaderFamilies =
    [
        "lilToon",
        "OccaSoftware",
        "VFX",
        "TextMeshPro",
        "Graphs_",
        "Pipeline_",
        "ProBuilder"
    ];

    public static UnityExportAuditReport Audit(string exportRoot)
    {
        if (string.IsNullOrWhiteSpace(exportRoot))
        {
            throw new ArgumentException("Export directory path cannot be empty.", nameof(exportRoot));
        }

        string resolvedRoot = Path.GetFullPath(exportRoot);
        if (!Directory.Exists(resolvedRoot))
        {
            throw new DirectoryNotFoundException($"Unity export directory does not exist: {resolvedRoot}");
        }

        string projectRoot = Directory.Exists(Path.Combine(resolvedRoot, ExportedProjectSubdir, AssetsDirName))
            ? Path.Combine(resolvedRoot, ExportedProjectSubdir)
            : resolvedRoot;

        string assetsDir = Path.Combine(projectRoot, AssetsDirName);
        if (!Directory.Exists(assetsDir))
        {
            throw new DirectoryNotFoundException($"Unity Assets directory not found under: {projectRoot}");
        }

        string projectSettingsDir = Path.Combine(projectRoot, ProjectSettingsDirName);
        bool hasProjectSettings = Directory.Exists(projectSettingsDir);
        string[] missingSettings = hasProjectSettings
            ? RequiredProjectSettings.Where(f => !File.Exists(Path.Combine(projectSettingsDir, f))).ToArray()
            : RequiredProjectSettings.ToArray();

        bool hasManifest = File.Exists(Path.Combine(projectRoot, PackagesDirName, ManifestFileName));

        string scenesDir = Path.Combine(assetsDir, "Scenes");
        string[] scenes = Directory.Exists(scenesDir)
            ? Directory.EnumerateFiles(scenesDir, "*.unity", SearchOption.AllDirectories)
                .Select(p => Path.GetRelativePath(assetsDir, p).Replace('\\', '/'))
                .OrderBy(p => p, StringComparer.Ordinal)
                .ToArray()
            : [];

        string shadersDir = Path.Combine(assetsDir, "Shader");
        string[] shaderFiles = Directory.Exists(shadersDir)
            ? Directory.EnumerateFiles(shadersDir, "*.shader", SearchOption.AllDirectories).ToArray()
            : [];

        int dummyShaderCount = 0;
        var families = new SortedSet<string>(StringComparer.Ordinal);
        foreach (string shaderFile in shaderFiles)
        {
            string name = Path.GetFileName(shaderFile);
            foreach (string family in TrackedShaderFamilies)
            {
                if (name.Contains(family, StringComparison.OrdinalIgnoreCase))
                {
                    families.Add(family.TrimEnd('_'));
                }
            }

            if (FileContainsMarker(shaderFile, DummyShaderMarker))
            {
                dummyShaderCount++;
            }
        }

        int materialCount = CountNonMetaFiles(Path.Combine(assetsDir, "Material"));
        int meshCount = CountNonMetaFiles(Path.Combine(assetsDir, "Mesh"));
        int textureCount = CountNonMetaFiles(Path.Combine(assetsDir, "Texture2D"));
        int animClipCount = CountNonMetaFiles(Path.Combine(assetsDir, "AnimationClip"));
        int animatorCount = CountNonMetaFiles(Path.Combine(assetsDir, "AnimatorController"));
        int audioCount = CountNonMetaFiles(Path.Combine(assetsDir, "AudioClip"));

        bool hasCharacter = animClipCount > 0 && animatorCount > 0 && families.Contains("lilToon");
        bool hasEnv = scenes.Length > 0 && materialCount > 0 && meshCount > 0 && textureCount > 0;

        return new UnityExportAuditReport(
            ExportDirectory: projectRoot,
            HasProjectSettings: hasProjectSettings,
            HasPackagesManifest: hasManifest,
            MissingCoreProjectSettings: missingSettings,
            Scenes: scenes,
            MaterialCount: materialCount,
            ShaderCount: shaderFiles.Length,
            DummyShaderCount: dummyShaderCount,
            MeshCount: meshCount,
            TextureCount: textureCount,
            AnimationClipCount: animClipCount,
            AnimatorControllerCount: animatorCount,
            AudioClipCount: audioCount,
            DetectedShaderFamilies: families.ToArray(),
            HasCharacterShadersAndAnimation: hasCharacter,
            HasEnvironmentRenderingAssets: hasEnv);
    }

    private static int CountNonMetaFiles(string directory)
    {
        if (!Directory.Exists(directory))
        {
            return 0;
        }

        return Directory
            .EnumerateFiles(directory, "*", SearchOption.AllDirectories)
            .Count(p => !p.EndsWith(".meta", StringComparison.OrdinalIgnoreCase));
    }

    private static bool FileContainsMarker(string filePath, string marker)
    {
        foreach (string line in File.ReadLines(filePath))
        {
            if (line.Contains(marker, StringComparison.Ordinal))
            {
                return true;
            }
        }

        return false;
    }
}
