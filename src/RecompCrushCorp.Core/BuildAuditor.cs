using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;

namespace RecompCrushCorp.Core;

public sealed record BuildAuditReport(
    string BuildDirectory,
    string? DataDirectory,
    string? UnityVersion,
    string ScriptingBackend,
    long TotalBytes,
    long ManagedBytes,
    long StreamingAssetsBytes,
    IReadOnlyList<string> NativePlugins,
    IReadOnlyList<string> WindowsOnlyBlockers,
    bool IsPortableWithoutNativeReplacements);

/// <summary>
/// Audits a shipped Unity build directory for scripting backend, size profile,
/// and cross-platform porting blockers (e.g., Windows-only native plugins).
/// </summary>
public static partial class BuildAuditor
{
    private const string DataFolderSuffix = "_Data";
    private const string ManagedFolderName = "Managed";
    private const string StreamingAssetsFolderName = "StreamingAssets";
    private const string PluginsFolderName = "Plugins";
    private const string GlobalGameManagersFileName = "globalgamemanagers";
    private const string AssemblyCSharpFileName = "Assembly-CSharp.dll";
    private const string GameAssemblyWindows = "GameAssembly.dll";
    private const string GameAssemblyLinux = "GameAssembly.so";
    private const string BurstGeneratedPrefix = "lib_burst_generated";
    private const int MaxGlobalGameManagersScanBytes = 4096;

    [GeneratedRegex(@"\b(?:20\d{2}|6000)\.\d+\.\d+[fpab]\d+\b", RegexOptions.CultureInvariant)]
    private static partial Regex UnityVersionRegex();

    public static BuildAuditReport Audit(string buildDirectory)
    {
        if (string.IsNullOrWhiteSpace(buildDirectory))
        {
            throw new ArgumentException("Build directory path cannot be empty.", nameof(buildDirectory));
        }

        string fullRoot = Path.GetFullPath(buildDirectory);
        if (!Directory.Exists(fullRoot))
        {
            throw new DirectoryNotFoundException($"Build directory does not exist: {fullRoot}");
        }

        string? dataDir = Directory
            .EnumerateDirectories(fullRoot, $"*{DataFolderSuffix}", SearchOption.TopDirectoryOnly)
            .OrderBy(p => p, StringComparer.Ordinal)
            .FirstOrDefault();

        long totalBytes = ComputeDirectorySize(fullRoot);
        long managedBytes = 0;
        long streamingAssetsBytes = 0;
        string? unityVersion = null;
        string scriptingBackend = DetectScriptingBackend(fullRoot, dataDir);
        var nativePlugins = new List<string>();
        var windowsBlockers = new List<string>();

        if (dataDir is not null)
        {
            string managedDir = Path.Combine(dataDir, ManagedFolderName);
            if (Directory.Exists(managedDir))
            {
                managedBytes = ComputeDirectorySize(managedDir);
            }

            string streamingDir = Path.Combine(dataDir, StreamingAssetsFolderName);
            if (Directory.Exists(streamingDir))
            {
                streamingAssetsBytes = ComputeDirectorySize(streamingDir);
            }

            string ggmPath = Path.Combine(dataDir, GlobalGameManagersFileName);
            if (File.Exists(ggmPath))
            {
                unityVersion = ExtractUnityVersion(ggmPath);
            }

            string pluginsDir = Path.Combine(dataDir, PluginsFolderName);
            if (Directory.Exists(pluginsDir))
            {
                foreach (string pluginPath in Directory.EnumerateFiles(pluginsDir, "*", SearchOption.AllDirectories)
                             .OrderBy(p => p, StringComparer.Ordinal))
                {
                    string relPath = Path.GetRelativePath(dataDir, pluginPath).Replace('\\', '/');
                    nativePlugins.Add(relPath);

                    string fileName = Path.GetFileName(pluginPath);
                    if (fileName.EndsWith(".dll", StringComparison.OrdinalIgnoreCase) &&
                        !fileName.StartsWith(BurstGeneratedPrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        windowsBlockers.Add(relPath);
                    }
                }
            }
        }

        return new BuildAuditReport(
            BuildDirectory: fullRoot,
            DataDirectory: dataDir,
            UnityVersion: unityVersion,
            ScriptingBackend: scriptingBackend,
            TotalBytes: totalBytes,
            ManagedBytes: managedBytes,
            StreamingAssetsBytes: streamingAssetsBytes,
            NativePlugins: nativePlugins,
            WindowsOnlyBlockers: windowsBlockers,
            IsPortableWithoutNativeReplacements: windowsBlockers.Count == 0);
    }

    private static string DetectScriptingBackend(string rootDir, string? dataDir)
    {
        if (File.Exists(Path.Combine(rootDir, GameAssemblyWindows)) ||
            File.Exists(Path.Combine(rootDir, GameAssemblyLinux)))
        {
            return "il2cpp";
        }

        if (dataDir is not null && File.Exists(Path.Combine(dataDir, ManagedFolderName, AssemblyCSharpFileName)))
        {
            return "mono";
        }

        return "unknown";
    }

    private static string? ExtractUnityVersion(string globalGameManagersPath)
    {
        byte[] buffer = new byte[MaxGlobalGameManagersScanBytes];
        using FileStream stream = File.OpenRead(globalGameManagersPath);
        int read = stream.Read(buffer, 0, buffer.Length);
        if (read <= 0)
        {
            return null;
        }

        string ascii = Encoding.ASCII.GetString(buffer, 0, read);
        Match match = UnityVersionRegex().Match(ascii);
        return match.Success ? match.Value : null;
    }

    private static long ComputeDirectorySize(string directory)
    {
        long sum = 0;
        foreach (string file in Directory.EnumerateFiles(directory, "*", SearchOption.AllDirectories))
        {
            sum += new FileInfo(file).Length;
        }

        return sum;
    }
}
