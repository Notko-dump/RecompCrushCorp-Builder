using System;
using System.IO;
using System.Text;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class AuditorTests : IDisposable
{
    private readonly string _tempRoot = Path.Combine(Path.GetTempPath(), $"recomp-crush-test-{Guid.NewGuid():N}");

    public AuditorTests()
    {
        Directory.CreateDirectory(_tempRoot);
    }

    [Fact]
    public void BuildAuditorDetectsMonoBackendUnityVersionAndWindowsBlockers()
    {
        string buildDir = Path.Combine(_tempRoot, "game");
        string dataDir = Path.Combine(buildDir, "CrushCorp_Data");
        string managedDir = Path.Combine(dataDir, "Managed");
        string pluginsDir = Path.Combine(dataDir, "Plugins", "x86_64");
        Directory.CreateDirectory(managedDir);
        Directory.CreateDirectory(pluginsDir);

        File.WriteAllBytes(Path.Combine(managedDir, "Assembly-CSharp.dll"), new byte[16]);
        File.WriteAllBytes(Path.Combine(dataDir, "globalgamemanagers"), Encoding.ASCII.GetBytes("header\06000.3.6f1\0tail"));
        File.WriteAllBytes(Path.Combine(pluginsDir, "lib_burst_generated.dll"), new byte[8]);
        File.WriteAllBytes(Path.Combine(pluginsDir, "RFLib_CNative_2018.dll"), new byte[8]);

        BuildAuditReport report = BuildAuditor.Audit(buildDir);

        Assert.Equal("mono", report.ScriptingBackend);
        Assert.Equal("6000.3.6f1", report.UnityVersion);
        Assert.False(report.IsPortableWithoutNativeReplacements);
        Assert.Equal(["Plugins/x86_64/RFLib_CNative_2018.dll"], report.WindowsOnlyBlockers);
    }

    [Fact]
    public void SourceAuditorFlagsWindowsDllImportAndCompilerGeneratedArtifacts()
    {
        string srcDir = Path.Combine(_tempRoot, "src");
        Directory.CreateDirectory(srcDir);

        File.WriteAllText(
            Path.Combine(srcDir, "LegacySave.cs"),
            """
            using System.Runtime.InteropServices;
            public class LegacySave {
                [DllImport("shlwapi.dll")]
                private static extern int StrCmpLogicalW(string a, string b);
            }
            """);

        File.WriteAllText(
            Path.Combine(srcDir, "__JobReflectionRegistrationOutput__1.cs"),
            "internal class __JobReflectionRegistrationOutput__1 {}");

        SourceAuditReport report = SourceAuditor.Audit(srcDir);

        Assert.Equal(2, report.CSharpFileCount);
        Assert.False(report.IsCrossPlatformReady);
        Assert.Equal(["shlwapi.dll"], report.WindowsPInvokeLibraries);
        Assert.Equal(["__JobReflectionRegistrationOutput__1.cs"], report.CompilerGeneratedFiles);
    }

    [Fact]
    public void SourceAuditorPassesCleanCrossPlatformCode()
    {
        string srcDir = Path.Combine(_tempRoot, "clean-src");
        Directory.CreateDirectory(srcDir);

        File.WriteAllText(
            Path.Combine(srcDir, "CleanSave.cs"),
            "using Unity.Entities;\npublic class CleanSave {}");

        SourceAuditReport report = SourceAuditor.Audit(srcDir);

        Assert.True(report.IsCrossPlatformReady);
        Assert.Empty(report.WindowsPInvokeLibraries);
        Assert.Contains("Unity.Entities", report.OptionalOrHeavyNamespaces);
    }

    public void Dispose()
    {
        if (Directory.Exists(_tempRoot))
        {
            Directory.Delete(_tempRoot, recursive: true);
        }
    }
}
