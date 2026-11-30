using System;
using System.IO;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class UnityExportAuditorTests : IDisposable
{
    private readonly string _tempRoot = Path.Combine(Path.GetTempPath(), $"recomp-unity-export-{Guid.NewGuid():N}");

    public UnityExportAuditorTests()
    {
        Directory.CreateDirectory(_tempRoot);
    }

    [Fact]
    public void AuditsCompleteExportAndFlagsDummyShaders()
    {
        string projectRoot = Path.Combine(_tempRoot, "ExportedProject");
        string assetsDir = Path.Combine(projectRoot, "Assets");
        string settingsDir = Path.Combine(projectRoot, "ProjectSettings");
        string packagesDir = Path.Combine(projectRoot, "Packages");

        Directory.CreateDirectory(Path.Combine(assetsDir, "Scenes"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "Shader"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "Material"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "Mesh"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "Texture2D"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "AnimationClip"));
        Directory.CreateDirectory(Path.Combine(assetsDir, "AnimatorController"));
        Directory.CreateDirectory(settingsDir);
        Directory.CreateDirectory(packagesDir);

        File.WriteAllText(Path.Combine(packagesDir, "manifest.json"), "{}");
        foreach (string file in new[]
                 {
                     "GraphicsSettings.asset",
                     "QualitySettings.asset",
                     "DynamicsManager.asset",
                     "InputManager.asset",
                     "TagManager.asset"
                 })
        {
            File.WriteAllText(Path.Combine(settingsDir, file), "%YAML 1.1");
        }

        File.WriteAllText(Path.Combine(assetsDir, "Scenes", "MainHub.unity"), "%YAML 1.1");
        File.WriteAllText(Path.Combine(assetsDir, "Material", "Hero.mat"), "%YAML 1.1");
        File.WriteAllText(Path.Combine(assetsDir, "Mesh", "Cube.asset"), "%YAML 1.1");
        File.WriteAllText(Path.Combine(assetsDir, "Texture2D", "Albedo.png"), "png");
        File.WriteAllText(Path.Combine(assetsDir, "AnimationClip", "Idle.anim"), "%YAML 1.1");
        File.WriteAllText(Path.Combine(assetsDir, "AnimatorController", "Hero.controller"), "%YAML 1.1");
        File.WriteAllText(
            Path.Combine(assetsDir, "Shader", "Hidden_lilToonLite.shader"),
            "Shader \"Hidden/lilToonLite\" {\n//DummyShaderTextExporter\n}");

        UnityExportAuditReport report = UnityExportAuditor.Audit(_tempRoot);

        Assert.True(report.HasProjectSettings);
        Assert.True(report.HasPackagesManifest);
        Assert.Empty(report.MissingCoreProjectSettings);
        Assert.Equal(["Scenes/MainHub.unity"], report.Scenes);
        Assert.Equal(1, report.ShaderCount);
        Assert.Equal(1, report.DummyShaderCount);
        Assert.Contains("lilToon", report.DetectedShaderFamilies);
        Assert.True(report.HasCharacterShadersAndAnimation);
        Assert.True(report.HasEnvironmentRenderingAssets);
    }

    public void Dispose()
    {
        if (Directory.Exists(_tempRoot))
        {
            Directory.Delete(_tempRoot, recursive: true);
        }
    }
}
