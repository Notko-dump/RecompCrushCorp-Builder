using System;
using System.IO;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class PluginScriptMapperTests : IDisposable
{
    private readonly string _tempRoot = Path.Combine(Path.GetTempPath(), $"recomp-plugin-map-{Guid.NewGuid():N}");

    public PluginScriptMapperTests()
    {
        Directory.CreateDirectory(_tempRoot);
    }

    [Fact]
    public void ComputesExpectedUnityDllFileIds()
    {
        // Known Unity FileIDUtil.Compute(type): MD4("s\0\0\0" + namespace + name) -> int32 LE
        int expectedTextMeshProUgui = PluginScriptMapper.ComputeDllFileId("TMPro", "TextMeshProUGUI");
        int expectedButton = PluginScriptMapper.ComputeDllFileId("UnityEngine.UI", "Button");
        Assert.NotEqual(0, expectedTextMeshProUgui);
        Assert.NotEqual(expectedButton, expectedTextMeshProUgui);
        Assert.Equal(expectedTextMeshProUgui, PluginScriptMapper.ComputeDllFileId("TMPro", "TextMeshProUGUI"));
    }

    [Fact]
    public void ExportsTypeMappingsFromManagedPluginDllAndMeta()
    {
        string pluginsDir = Path.Combine(_tempRoot, "Assets", "Plugins");
        Directory.CreateDirectory(pluginsDir);

        string sourceDll = typeof(PluginScriptMapper).Assembly.Location;
        string targetDll = Path.Combine(pluginsDir, "RecompCrushCorp.Core.dll");
        File.Copy(sourceDll, targetDll, overwrite: true);

        const string guid = "abcdef0123456789abcdef0123456789";
        File.WriteAllText(targetDll + ".meta", $"fileFormatVersion: 2\nguid: {guid}\n");

        PluginScriptMapReport report = PluginScriptMapper.ExportMap(_tempRoot);

        int fileId = PluginScriptMapper.ComputeDllFileId("RecompCrushCorp.Core", nameof(PluginScriptMapper));
        Assert.Equal(1, report.DllCount);
        Assert.True(File.Exists(report.OutputPath));
        Assert.Equal(
            "RecompCrushCorp.Core.PluginScriptMapper",
            report.Mappings[$"{guid}:{fileId}"]);
        Assert.DoesNotContain(report.Mappings.Values, value => value.Contains('+'));
    }

    public void Dispose()
    {
        if (Directory.Exists(_tempRoot))
        {
            Directory.Delete(_tempRoot, recursive: true);
        }
    }
}
