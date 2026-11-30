using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using RecompCrushCorp.Core;

namespace RecompCrushCorp.Cli;

public static class Program
{
    public static int Main(string[] args) => CliRunner.Run(args, Console.Out, Console.Error);
}

/// <summary>
/// Headless CLI entrypoint for testing and auditing CrushCorp decompilation artifacts.
/// </summary>
public static class CliRunner
{
    private const int ExitSuccess = 0;
    private const int ExitUsageError = 2;
    private const int ExitAuditFailed = 3;
    private const int ExitIoError = 4;

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true
    };

    public static int Run(string[] args, TextWriter stdout, TextWriter stderr)
    {
        if (args.Length == 0 || args[0] is "-h" or "--help" or "help")
        {
            PrintHelp(stdout);
            return ExitSuccess;
        }

        bool asJson = args.Contains("--json", StringComparer.Ordinal);
        bool strict = args.Contains("--strict", StringComparer.Ordinal);
        string[] positional = args
            .Where(a => a is not "--json" and not "--strict")
            .ToArray();

        if (positional.Length == 0)
        {
            PrintHelp(stderr);
            return ExitUsageError;
        }

        string command = positional[0];
        string[] rest = positional[1..];

        try
        {
            return command switch
            {
                "natural-sort" => HandleNaturalSort(rest, asJson, stdout, stderr),
                "save-slot" => HandleSaveSlot(rest, asJson, stdout, stderr),
                "audit-build" => HandleAuditBuild(rest, asJson, strict, stdout, stderr),
                "audit-source" => HandleAuditSource(rest, asJson, strict, stdout, stderr),
                "audit-unity-export" => HandleAuditUnityExport(rest, asJson, strict, stdout, stderr),
                "export-plugin-script-map" => HandleExportPluginScriptMap(rest, asJson, stdout, stderr),
                "native-info" => HandleNativeInfo(asJson, strict, stdout, stderr),
                "fracture-demo" => HandleFractureDemo(asJson, stdout, stderr),
                _ => UnknownCommand(command, stderr)
            };
        }
        catch (DirectoryNotFoundException ex)
        {
            stderr.WriteLine($"Error: {ex.Message}");
            return ExitIoError;
        }
        catch (ArgumentException ex)
        {
            stderr.WriteLine($"Error: {ex.Message}");
            return ExitUsageError;
        }
    }

    private static int HandleNaturalSort(string[] items, bool asJson, TextWriter stdout, TextWriter stderr)
    {
        if (items.Length == 0)
        {
            stderr.WriteLine("Usage: natural-sort [--json] <item1> <item2> ...");
            return ExitUsageError;
        }

        string[] sorted = items.OrderBy(x => x, NaturalSortComparer.Instance).ToArray();
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(sorted, JsonOptions));
        }
        else
        {
            foreach (string item in sorted)
            {
                stdout.WriteLine(item);
            }
        }

        return ExitSuccess;
    }

    private static int HandleSaveSlot(string[] items, bool asJson, TextWriter stdout, TextWriter stderr)
    {
        if (items.Length == 0)
        {
            stderr.WriteLine("Usage: save-slot [--json] <file1> <file2> ...");
            return ExitUsageError;
        }

        IReadOnlyList<SaveSlotEntry> parsed = SaveSlotParser.ParseAndSort(items);
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(parsed, JsonOptions));
        }
        else
        {
            foreach (SaveSlotEntry entry in parsed)
            {
                stdout.WriteLine($"Slot {entry.SlotIndex}: {entry.FileName}");
            }
        }

        return ExitSuccess;
    }

    private static int HandleAuditBuild(string[] args, bool asJson, bool strict, TextWriter stdout, TextWriter stderr)
    {
        if (args.Length != 1)
        {
            stderr.WriteLine("Usage: audit-build [--json] [--strict] <build-dir>");
            return ExitUsageError;
        }

        BuildAuditReport report = BuildAuditor.Audit(args[0]);
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(report, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Build Directory: {report.BuildDirectory}");
            stdout.WriteLine($"Unity Version:   {report.UnityVersion ?? "unknown"}");
            stdout.WriteLine($"Backend:         {report.ScriptingBackend}");
            stdout.WriteLine($"Total Size:      {report.TotalBytes:N0} bytes");
            stdout.WriteLine($"Managed Size:    {report.ManagedBytes:N0} bytes");
            stdout.WriteLine($"StreamingAssets: {report.StreamingAssetsBytes:N0} bytes");
            stdout.WriteLine($"Windows Blockers:{report.WindowsOnlyBlockers.Count}");
            foreach (string blocker in report.WindowsOnlyBlockers)
            {
                stdout.WriteLine($"  - {blocker}");
            }
        }

        return strict && !report.IsPortableWithoutNativeReplacements ? ExitAuditFailed : ExitSuccess;
    }

    private static int HandleAuditSource(string[] args, bool asJson, bool strict, TextWriter stdout, TextWriter stderr)
    {
        if (args.Length != 1)
        {
            stderr.WriteLine("Usage: audit-source [--json] [--strict] <source-dir>");
            return ExitUsageError;
        }

        SourceAuditReport report = SourceAuditor.Audit(args[0]);
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(report, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Source Directory:   {report.SourceDirectory}");
            stdout.WriteLine($"C# Files:           {report.CSharpFileCount}");
            stdout.WriteLine($"P/Invoke Findings:  {report.PInvokeFindings.Count}");
            stdout.WriteLine($"Windows P/Invokes:  {report.WindowsPInvokeLibraries.Count}");
            stdout.WriteLine($"Generated Files:    {report.CompilerGeneratedFiles.Count}");
            stdout.WriteLine($"Cross-Platform Ready: {report.IsCrossPlatformReady}");
        }

        return strict && !report.IsCrossPlatformReady ? ExitAuditFailed : ExitSuccess;
    }

    private static int HandleAuditUnityExport(string[] args, bool asJson, bool strict, TextWriter stdout, TextWriter stderr)
    {
        if (args.Length != 1)
        {
            stderr.WriteLine("Usage: audit-unity-export [--json] [--strict] <export-dir>");
            return ExitUsageError;
        }

        UnityExportAuditReport report = UnityExportAuditor.Audit(args[0]);
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(report, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Export Directory:  {report.ExportDirectory}");
            stdout.WriteLine($"ProjectSettings:   {report.HasProjectSettings} (missing: {report.MissingCoreProjectSettings.Count})");
            stdout.WriteLine($"Packages Manifest: {report.HasPackagesManifest}");
            stdout.WriteLine($"Scenes:            {report.Scenes.Count}");
            stdout.WriteLine($"Materials/Shaders: {report.MaterialCount} / {report.ShaderCount} (dummy: {report.DummyShaderCount})");
            stdout.WriteLine($"Meshes/Textures:   {report.MeshCount} / {report.TextureCount}");
            stdout.WriteLine($"Animations/Ctrl:   {report.AnimationClipCount} / {report.AnimatorControllerCount}");
            stdout.WriteLine($"AudioClips:        {report.AudioClipCount}");
            stdout.WriteLine($"Character Ready:   {report.HasCharacterShadersAndAnimation}");
            stdout.WriteLine($"Environment Ready: {report.HasEnvironmentRenderingAssets}");
        }

        bool isHealthy = report.HasProjectSettings &&
                         report.MissingCoreProjectSettings.Count == 0 &&
                         report.HasCharacterShadersAndAnimation &&
                         report.HasEnvironmentRenderingAssets &&
                         report.DummyShaderCount == 0 &&
                         report.HasPackagesManifest;

        return strict && !isHealthy ? ExitAuditFailed : ExitSuccess;
    }

    private static int HandleExportPluginScriptMap(string[] args, bool asJson, TextWriter stdout, TextWriter stderr)
    {
        if (args.Length is < 1 or > 2)
        {
            stderr.WriteLine("Usage: export-plugin-script-map [--json] <unity-project-dir> [output-json]");
            return ExitUsageError;
        }

        string? outPath = args.Length == 2 ? args[1] : null;
        PluginScriptMapReport report = PluginScriptMapper.ExportMap(args[0], outPath);
        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(new
            {
                report.DllCount,
                report.TypeCount,
                report.OutputPath
            }, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Exported {report.TypeCount} plugin type mappings from {report.DllCount} DLLs to {report.OutputPath}");
        }

        return ExitSuccess;
    }

    private static int HandleNativeInfo(bool asJson, bool strict, TextWriter stdout, TextWriter stderr)
    {
        bool loaded = NativeBridge.TryGetAbiVersion(out uint abiVersion, out string? error);
        var payload = new
        {
            Loaded = loaded,
            AbiVersion = loaded ? (uint?)abiVersion : null,
            LibraryPath = NativeBridge.ResolvedLibraryPath,
            Error = error
        };

        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(payload, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Native Loaded: {loaded}");
            if (loaded)
            {
                stdout.WriteLine($"ABI Version:   {abiVersion}");
                stdout.WriteLine($"Library Path:  {NativeBridge.ResolvedLibraryPath ?? "default"}");
            }
            else
            {
                stderr.WriteLine($"Native Load Error: {error}");
            }
        }

        return strict && !loaded ? ExitAuditFailed : ExitSuccess;
    }

    private static int HandleFractureDemo(bool asJson, TextWriter stdout, TextWriter stderr)
    {
        if (!NativeBridge.TryGetAbiVersion(out _, out string? error))
        {
            stderr.WriteLine($"Error: crush_native library not loaded ({error}).");
            return ExitIoError;
        }

        CrushVec3[] vertices =
        [
            new(-1f, -1f, -1f),
            new(1f, -1f, -1f),
            new(1f, 1f, -1f),
            new(-1f, 1f, -1f),
            new(-1f, -1f, 1f),
            new(1f, -1f, 1f),
            new(1f, 1f, 1f),
            new(-1f, 1f, 1f)
        ];
        uint[] indices =
        [
            0, 2, 1, 0, 3, 2,
            4, 5, 6, 4, 6, 7,
            0, 1, 5, 0, 5, 4,
            2, 3, 7, 2, 7, 6,
            0, 4, 7, 0, 7, 3,
            1, 2, 6, 1, 6, 5
        ];

        CrushSliceSummary summary = NativeBridge.SliceMeshByPlane(
            vertices,
            indices,
            new CrushVec3(0f, 0f, 0f),
            new CrushVec3(0f, 1f, 0f));

        if (asJson)
        {
            stdout.WriteLine(JsonSerializer.Serialize(summary, JsonOptions));
        }
        else
        {
            stdout.WriteLine($"Front: {summary.FrontVertexCount} verts, {summary.FrontIndexCount / 3} tris");
            stdout.WriteLine($"Back:  {summary.BackVertexCount} verts, {summary.BackIndexCount / 3} tris");
        }

        return ExitSuccess;
    }

    private static int UnknownCommand(string command, TextWriter stderr)
    {
        stderr.WriteLine($"Unknown command: '{command}'. Run with --help for usage.");
        return ExitUsageError;
    }

    private static void PrintHelp(TextWriter writer)
    {
        writer.WriteLine("RecompCrushCorp Headless CLI");
        writer.WriteLine("Commands:");
        writer.WriteLine("  natural-sort [--json] <items...>         Sort strings with cross-platform natural ordering");
        writer.WriteLine("  save-slot [--json] <files...>            Parse and sort SaveData<N> slot filenames");
        writer.WriteLine("  audit-build [--json] [--strict] <dir>         Audit a shipped Unity build directory");
        writer.WriteLine("  audit-source [--json] [--strict] <dir>        Audit decompiled C# source for portability");
        writer.WriteLine("  audit-unity-export [--json] [--strict] <dir>  Audit an AssetRipper-exported Unity project");
        writer.WriteLine("  export-plugin-script-map [--json] <dir> [out] Export Assets/Plugins DLL guid:fileID map");
        writer.WriteLine("  native-info [--json] [--strict]               Inspect loaded Rust crush_native FFI status");
        writer.WriteLine("  fracture-demo [--json]                   Run a headless Rust planar slice on a unit cube");
    }
}
