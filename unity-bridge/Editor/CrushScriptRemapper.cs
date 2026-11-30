#if UNITY_EDITOR
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEngine;

namespace RecompCrushCorp.Editor
{
    /// <summary>
    /// Remaps serialized <c>m_Script</c> references pointing to removed AssetRipper plugin DLLs
    /// back to active runtime <see cref="MonoScript"/> assets supplied by UPM/Editor packages.
    /// </summary>
    public static class CrushScriptRemapper
    {
        private static readonly Regex JsonEntryRegex = new Regex(
            "\"([0-9a-fA-F]{32}:-?\\d+)\"\\s*:\\s*\"([^\"]+)\"",
            RegexOptions.Compiled);

        private static readonly Regex ScriptRefRegex = new Regex(
            @"m_Script:\s*\{fileID:\s*(-?\d+),\s*guid:\s*([0-9a-fA-F]{32}),\s*type:\s*\d+\}",
            RegexOptions.Compiled);

        private struct ScriptTarget
        {
            public string Guid;
            public long FileId;
        }

        private static bool _remapped;

        public static void RemapPluginScripts()
        {
            if (_remapped)
            {
                return;
            }
            _remapped = true;

            string projectRoot = Directory.GetParent(Application.dataPath).FullName;
            string mapPath = Path.Combine(projectRoot, "CrushPluginScriptMap.json");
            if (!File.Exists(mapPath))
            {
                Debug.Log("[RecompCrushCorp] No CrushPluginScriptMap.json found; skipping script remapping.");
                return;
            }

            Dictionary<string, string> pluginMap = LoadPluginMap(mapPath);
            if (pluginMap.Count == 0)
            {
                Debug.Log("[RecompCrushCorp] CrushPluginScriptMap.json has 0 entries.");
                return;
            }

            Dictionary<string, ScriptTarget> runtimeTargets = BuildRuntimeTargetMap();
            string[] extensions = new[] { ".unity", ".prefab", ".asset" };

            int scannedFiles = 0;
            int modifiedFiles = 0;
            int remappedRefs = 0;
            int alreadyValidRefs = 0;
            var unresolved = new Dictionary<string, int>(StringComparer.Ordinal);

            foreach (string path in Directory.EnumerateFiles(Application.dataPath, "*.*", SearchOption.AllDirectories))
            {
                string ext = Path.GetExtension(path);
                if (!extensions.Contains(ext, StringComparer.OrdinalIgnoreCase))
                {
                    continue;
                }

                scannedFiles++;
                string original = File.ReadAllText(path);
                if (!original.Contains("m_Script:"))
                {
                    continue;
                }

                bool fileChanged = false;
                string updated = ScriptRefRegex.Replace(original, match =>
                {
                    string oldFileId = match.Groups[1].Value;
                    string oldGuid = match.Groups[2].Value.ToLowerInvariant();
                    string key = oldGuid + ":" + oldFileId;

                    if (!pluginMap.TryGetValue(key, out string fullTypeName))
                    {
                        return match.Value;
                    }

                    if (!TryResolveTarget(runtimeTargets, fullTypeName, out ScriptTarget target))
                    {
                        unresolved[fullTypeName] = unresolved.TryGetValue(fullTypeName, out int c) ? c + 1 : 1;
                        return match.Value;
                    }

                    if (string.Equals(target.Guid, oldGuid, StringComparison.OrdinalIgnoreCase) &&
                        string.Equals(target.FileId.ToString(), oldFileId, StringComparison.Ordinal))
                    {
                        alreadyValidRefs++;
                        return match.Value;
                    }

                    fileChanged = true;
                    remappedRefs++;
                    return "m_Script: {fileID: " + target.FileId + ", guid: " + target.Guid + ", type: 3}";
                });

                if (fileChanged)
                {
                    File.WriteAllText(path, updated, new UTF8Encoding(false));
                    modifiedFiles++;
                }
            }

            Debug.Log(
                "[RecompCrushCorp] Script remap complete: scannedFiles=" + scannedFiles +
                ", modifiedFiles=" + modifiedFiles +
                ", remappedRefs=" + remappedRefs +
                ", alreadyValid=" + alreadyValidRefs +
                ", unresolvedTypes=" + unresolved.Count);

            foreach (KeyValuePair<string, int> kv in unresolved.OrderByDescending(x => x.Value).Take(25))
            {
                Debug.LogWarning("[RecompCrushCorp] Unresolved plugin script type: " + kv.Key + " (" + kv.Value + " refs)");
            }

            if (modifiedFiles > 0)
            {
                AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            }
        }

        private static Dictionary<string, string> LoadPluginMap(string mapPath)
        {
            var result = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            string json = File.ReadAllText(mapPath);
            foreach (Match m in JsonEntryRegex.Matches(json))
            {
                result[m.Groups[1].Value.ToLowerInvariant()] = m.Groups[2].Value;
            }
            return result;
        }

        private static Dictionary<string, ScriptTarget> BuildRuntimeTargetMap()
        {
            var targets = new Dictionary<string, ScriptTarget>(StringComparer.Ordinal);
            MonoScript[] scripts = MonoImporter.GetAllRuntimeMonoScripts();
            foreach (MonoScript ms in scripts)
            {
                if (ms == null)
                {
                    continue;
                }

                Type cls = ms.GetClass();
                if (cls == null || string.IsNullOrEmpty(cls.FullName))
                {
                    continue;
                }

                if (!AssetDatabase.TryGetGUIDAndLocalFileIdentifier(ms, out string guid, out long fileId) ||
                    string.IsNullOrEmpty(guid))
                {
                    continue;
                }

                string normalizedGuid = guid.ToLowerInvariant();
                if (!targets.ContainsKey(cls.FullName))
                {
                    targets[cls.FullName] = new ScriptTarget { Guid = normalizedGuid, FileId = fileId };
                }
            }

            return targets;
        }

        private static bool TryResolveTarget(
            Dictionary<string, ScriptTarget> runtimeTargets,
            string fullTypeName,
            out ScriptTarget target)
        {
            if (runtimeTargets.TryGetValue(fullTypeName, out target))
            {
                return true;
            }

            // Common namespace migrations (e.g. Cinemachine 2 -> 3, Legacy PostProcessing/URP)
            if (fullTypeName.StartsWith("Cinemachine.", StringComparison.Ordinal))
            {
                string v3 = "Unity.Cinemachine." + fullTypeName.Substring("Cinemachine.".Length);
                if (runtimeTargets.TryGetValue(v3, out target))
                {
                    return true;
                }
            }

            return false;
        }
    }
}
#endif
