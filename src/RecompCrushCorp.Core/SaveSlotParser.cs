using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace RecompCrushCorp.Core;

public sealed record SaveSlotEntry(string FileName, int SlotIndex);

/// <summary>
/// Parses and naturally sorts CrushCorp save slot filenames (SaveData&lt;index&gt;).
/// </summary>
public static class SaveSlotParser
{
    public const string SaveSlotMarker = "SaveData";

    public static bool TryParseSlotIndex(string fileNameOrPath, out int index)
    {
        index = -1;
        if (string.IsNullOrWhiteSpace(fileNameOrPath))
        {
            return false;
        }

        string fileName = Path.GetFileName(fileNameOrPath);
        int markerOffset = fileName.LastIndexOf(SaveSlotMarker, StringComparison.Ordinal);
        if (markerOffset < 0)
        {
            return false;
        }

        string suffix = fileName[(markerOffset + SaveSlotMarker.Length)..];
        string digits = new(suffix.Where(char.IsDigit).ToArray());
        if (digits.Length == 0)
        {
            return false;
        }

        return int.TryParse(digits, out index);
    }

    public static IReadOnlyList<SaveSlotEntry> ParseAndSort(IEnumerable<string> fileNames)
    {
        ArgumentNullException.ThrowIfNull(fileNames);

        return fileNames
            .OrderBy(name => name, NaturalSortComparer.Instance)
            .Select(name => TryParseSlotIndex(name, out int idx) ? new SaveSlotEntry(Path.GetFileName(name), idx) : null)
            .Where(entry => entry is not null)
            .Cast<SaveSlotEntry>()
            .ToArray();
    }
}
