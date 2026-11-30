using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;

namespace RecompCrushCorp.Core;

public sealed record PInvokeFinding(string RelativePath, int LineNumber, string LibraryName, string LineText);

public sealed record SourceAuditReport(
    string SourceDirectory,
    int CSharpFileCount,
    IReadOnlyList<PInvokeFinding> PInvokeFindings,
    IReadOnlyList<string> WindowsPInvokeLibraries,
    IReadOnlyList<string> CompilerGeneratedFiles,
    IReadOnlyList<string> OptionalOrHeavyNamespaces,
    bool IsCrossPlatformReady);

/// <summary>
/// Scans a decompiled C# source directory for Windows-only P/Invoke declarations,
/// DOTS compiler-generated artifacts, and optional/heavy Unity namespace references.
/// </summary>
public static partial class SourceAuditor
{
    private const string CSharpSearchPattern = "*.cs";
    private const string CodegenMarker = "__codegen__";
    private const string JobReflectionPrefix = "__JobReflectionRegistrationOutput__";
    private const string AssemblyTypeRegistryFile = "AssemblyTypeRegistry.cs";

    private static readonly HashSet<string> WindowsLibraries = new(StringComparer.OrdinalIgnoreCase)
    {
        "shlwapi",
        "shlwapi.dll",
        "user32",
        "user32.dll",
        "kernel32",
        "kernel32.dll",
        "advapi32",
        "advapi32.dll",
        "shell32",
        "shell32.dll",
        "gdi32",
        "gdi32.dll",
        "ole32",
        "ole32.dll",
        "winmm",
        "winmm.dll"
    };

    private static readonly string[] TrackedNamespaces =
    [
        "Unity.Entities",
        "Unity.Burst",
        "Unity.RenderPipelines.Universal",
        "Unity.RenderPipelines.HighDefinition",
        "UnityEngine.XR",
        "Unity.XR",
        "RayFire",
        "MagicaCloth2"
    ];

    [GeneratedRegex(@"\[DllImport\(\s*""([^""]+)""", RegexOptions.CultureInvariant)]
    private static partial Regex DllImportRegex();

    public static SourceAuditReport Audit(string sourceDirectory)
    {
        if (string.IsNullOrWhiteSpace(sourceDirectory))
        {
            throw new ArgumentException("Source directory path cannot be empty.", nameof(sourceDirectory));
        }

        string fullRoot = Path.GetFullPath(sourceDirectory);
        if (!Directory.Exists(fullRoot))
        {
            throw new DirectoryNotFoundException($"Source directory does not exist: {fullRoot}");
        }

        string[] csFiles = Directory
            .EnumerateFiles(fullRoot, CSharpSearchPattern, SearchOption.AllDirectories)
            .OrderBy(p => p, StringComparer.Ordinal)
            .ToArray();

        var pinvokeFindings = new List<PInvokeFinding>();
        var windowsLibs = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        var generatedFiles = new List<string>();
        var detectedNamespaces = new SortedSet<string>(StringComparer.Ordinal);

        foreach (string filePath in csFiles)
        {
            string relPath = Path.GetRelativePath(fullRoot, filePath).Replace('\\', '/');
            string fileName = Path.GetFileName(filePath);

            bool hasCodegenName = fileName.StartsWith(JobReflectionPrefix, StringComparison.Ordinal) ||
                                  string.Equals(fileName, AssemblyTypeRegistryFile, StringComparison.Ordinal);
            bool hasCodegenContent = false;

            int lineNumber = 0;
            foreach (string line in File.ReadLines(filePath))
            {
                lineNumber++;

                if (!hasCodegenContent && line.Contains(CodegenMarker, StringComparison.Ordinal))
                {
                    hasCodegenContent = true;
                }

                Match dllImportMatch = DllImportRegex().Match(line);
                if (dllImportMatch.Success)
                {
                    string libraryName = dllImportMatch.Groups[1].Value;
                    pinvokeFindings.Add(new PInvokeFinding(relPath, lineNumber, libraryName, line.Trim()));
                    if (WindowsLibraries.Contains(libraryName))
                    {
                        windowsLibs.Add(libraryName);
                    }
                }

                foreach (string ns in TrackedNamespaces)
                {
                    if (line.Contains(ns, StringComparison.Ordinal))
                    {
                        detectedNamespaces.Add(ns);
                    }
                }
            }

            if (hasCodegenName || hasCodegenContent)
            {
                generatedFiles.Add(relPath);
            }
        }

        return new SourceAuditReport(
            SourceDirectory: fullRoot,
            CSharpFileCount: csFiles.Length,
            PInvokeFindings: pinvokeFindings,
            WindowsPInvokeLibraries: windowsLibs.ToArray(),
            CompilerGeneratedFiles: generatedFiles,
            OptionalOrHeavyNamespaces: detectedNamespaces.ToArray(),
            IsCrossPlatformReady: windowsLibs.Count == 0);
    }
}
