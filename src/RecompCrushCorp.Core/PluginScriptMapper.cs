using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection.Metadata;
using System.Reflection.PortableExecutable;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace RecompCrushCorp.Core;

public sealed class PluginScriptMapReport
{
    public int DllCount { get; init; }
    public int TypeCount { get; init; }
    public string OutputPath { get; init; } = string.Empty;
    public Dictionary<string, string> Mappings { get; init; } = new(StringComparer.OrdinalIgnoreCase);
}

/// <summary>
/// Exports a lookup map of Unity DLL script references (<c>guid:fileID</c> to CLR type name)
/// before duplicate Unity/framework plugin DLLs are replaced by UPM packages.
/// </summary>
public static class PluginScriptMapper
{
    private static readonly Regex MetaGuidRegex = new(
        @"^guid:\s*([0-9a-fA-F]{32})\s*$",
        RegexOptions.Multiline | RegexOptions.Compiled);

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true
    };

    /// <summary>
    /// Computes Unity's signed 32-bit local <c>fileID</c> for a managed class inside a plugin DLL
    /// (<c>BitConverter.ToInt32(MD4("s\0\0\0" + ns + name), 0)</c>).
    /// </summary>
    public static int ComputeDllFileId(string? typeNamespace, string typeName)
    {
        ArgumentException.ThrowIfNullOrEmpty(typeName);
        string input = "s\0\0\0" + (typeNamespace ?? string.Empty) + typeName;
        byte[] digest = Md4.ComputeHash(Encoding.UTF8.GetBytes(input));
        return BitConverter.ToInt32(digest, 0);
    }

    public static PluginScriptMapReport ExportMap(string unityProjectRoot, string? outputPath = null)
    {
        string root = Path.GetFullPath(unityProjectRoot);
        if (!Directory.Exists(root))
        {
            throw new DirectoryNotFoundException($"Unity project directory not found: '{root}'.");
        }

        string pluginsDir = Path.Combine(root, "Assets", "Plugins");
        string resolvedOutput = string.IsNullOrWhiteSpace(outputPath)
            ? Path.Combine(root, "CrushPluginScriptMap.json")
            : Path.GetFullPath(outputPath);

        var mappings = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        int dllCount = 0;

        if (Directory.Exists(pluginsDir))
        {
            foreach (string dllPath in Directory.EnumerateFiles(pluginsDir, "*.dll", SearchOption.AllDirectories))
            {
                string metaPath = dllPath + ".meta";
                if (!File.Exists(metaPath))
                {
                    continue;
                }

                string metaText = File.ReadAllText(metaPath);
                Match guidMatch = MetaGuidRegex.Match(metaText);
                if (!guidMatch.Success)
                {
                    continue;
                }

                string dllGuid = guidMatch.Groups[1].Value.ToLowerInvariant();
                dllCount++;
                ReadDllTypes(dllPath, dllGuid, mappings);
            }
        }

        var report = new PluginScriptMapReport
        {
            DllCount = dllCount,
            TypeCount = mappings.Count,
            OutputPath = resolvedOutput,
            Mappings = mappings
        };

        string? parent = Path.GetDirectoryName(resolvedOutput);
        if (!string.IsNullOrEmpty(parent))
        {
            Directory.CreateDirectory(parent);
        }

        File.WriteAllText(resolvedOutput, JsonSerializer.Serialize(report, JsonOptions));
        return report;
    }

    private static void ReadDllTypes(string dllPath, string dllGuid, Dictionary<string, string> mappings)
    {
        using FileStream stream = File.OpenRead(dllPath);
        using var peReader = new PEReader(stream);
        if (!peReader.HasMetadata)
        {
            return;
        }

        MetadataReader reader = peReader.GetMetadataReader();
        foreach (TypeDefinitionHandle handle in reader.TypeDefinitions)
        {
            TypeDefinition typeDef = reader.GetTypeDefinition(handle);
            string typeName = StripGenericArity(reader.GetString(typeDef.Name));
            if (string.IsNullOrEmpty(typeName) || typeName == "<Module>" || typeName.StartsWith("<", StringComparison.Ordinal))
            {
                continue;
            }

            string rootNamespace = ResolveNamespace(reader, typeDef);
            string fullName = BuildFullName(reader, typeDef, typeName, rootNamespace);
            int fileId = ComputeDllFileId(rootNamespace, typeName);
            mappings[$"{dllGuid}:{fileId}"] = fullName;
        }
    }

    private static string ResolveNamespace(MetadataReader reader, TypeDefinition typeDef)
    {
        TypeDefinition current = typeDef;
        while (true)
        {
            TypeDefinitionHandle declaring = current.GetDeclaringType();
            if (declaring.IsNil)
            {
                return reader.GetString(current.Namespace);
            }

            current = reader.GetTypeDefinition(declaring);
        }
    }

    private static string BuildFullName(
        MetadataReader reader,
        TypeDefinition typeDef,
        string leafName,
        string rootNamespace)
    {
        var nestedParts = new List<string> { leafName };
        TypeDefinition current = typeDef;
        while (true)
        {
            TypeDefinitionHandle declaring = current.GetDeclaringType();
            if (declaring.IsNil)
            {
                break;
            }

            current = reader.GetTypeDefinition(declaring);
            nestedParts.Add(StripGenericArity(reader.GetString(current.Name)));
        }

        nestedParts.Reverse();
        string combined = string.Join("+", nestedParts);
        return string.IsNullOrEmpty(rootNamespace) ? combined : $"{rootNamespace}.{combined}";
    }

    private static string StripGenericArity(string name)
    {
        int backtick = name.IndexOf('`');
        return backtick > 0 ? name[..backtick] : name;
    }

    /// <summary>
    /// Minimal RFC 1320 MD4 digest used by Unity's Asset Pipeline for managed DLL FileIDs.
    /// </summary>
    private static class Md4
    {
        public static byte[] ComputeHash(byte[] input)
        {
            int origLen = input.Length;
            int padLen = ((origLen + 8) / 64 + 1) * 64;
            byte[] padded = new byte[padLen];
            Buffer.BlockCopy(input, 0, padded, 0, origLen);
            padded[origLen] = 0x80;
            ulong bitLen = (ulong)origLen * 8UL;
            BitConverter.TryWriteBytes(padded.AsSpan(padLen - 8, 8), bitLen);

            uint a = 0x67452301u;
            uint b = 0xEFCDAB89u;
            uint c = 0x98BADCFEu;
            uint d = 0x10325476u;

            uint[] x = new uint[16];
            for (int offset = 0; offset < padLen; offset += 64)
            {
                for (int i = 0; i < 16; i++)
                {
                    x[i] = BitConverter.ToUInt32(padded, offset + i * 4);
                }

                uint aa = a, bb = b, cc = c, dd = d;

                for (int i = 0; i < 16; i += 4)
                {
                    a = R1(a, b, c, d, x[i], 3);
                    d = R1(d, a, b, c, x[i + 1], 7);
                    c = R1(c, d, a, b, x[i + 2], 11);
                    b = R1(b, c, d, a, x[i + 3], 19);
                }

                for (int i = 0; i < 4; i++)
                {
                    a = R2(a, b, c, d, x[i], 3);
                    d = R2(d, a, b, c, x[i + 4], 5);
                    c = R2(c, d, a, b, x[i + 8], 9);
                    b = R2(b, c, d, a, x[i + 12], 13);
                }

                int[] r3Idx = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15];
                for (int i = 0; i < 16; i += 4)
                {
                    a = R3(a, b, c, d, x[r3Idx[i]], 3);
                    d = R3(d, a, b, c, x[r3Idx[i + 1]], 9);
                    c = R3(c, d, a, b, x[r3Idx[i + 2]], 11);
                    b = R3(b, c, d, a, x[r3Idx[i + 3]], 15);
                }

                a += aa;
                b += bb;
                c += cc;
                d += dd;
            }

            byte[] result = new byte[16];
            BitConverter.TryWriteBytes(result.AsSpan(0, 4), a);
            BitConverter.TryWriteBytes(result.AsSpan(4, 4), b);
            BitConverter.TryWriteBytes(result.AsSpan(8, 4), c);
            BitConverter.TryWriteBytes(result.AsSpan(12, 4), d);
            return result;
        }

        private static uint RotL(uint value, int bits) => (value << bits) | (value >> (32 - bits));
        private static uint F(uint x, uint y, uint z) => (x & y) | (~x & z);
        private static uint G(uint x, uint y, uint z) => (x & y) | (x & z) | (y & z);
        private static uint H(uint x, uint y, uint z) => x ^ y ^ z;
        private static uint R1(uint a, uint b, uint c, uint d, uint xk, int s) => RotL(a + F(b, c, d) + xk, s);
        private static uint R2(uint a, uint b, uint c, uint d, uint xk, int s) => RotL(a + G(b, c, d) + xk + 0x5A827999u, s);
        private static uint R3(uint a, uint b, uint c, uint d, uint xk, int s) => RotL(a + H(b, c, d) + xk + 0x6ED9EBA1u, s);
    }
}
