using System;
using System.Collections.Generic;

namespace RecompCrushCorp.Core;

/// <summary>
/// Cross-platform natural string comparer matching Windows StrCmpLogicalW ordering
/// for save slot and asset filenames without native shlwapi.dll P/Invoke.
/// </summary>
public sealed class NaturalSortComparer : IComparer<string?>
{
    public static NaturalSortComparer Instance { get; } = new();

    public int Compare(string? left, string? right)
    {
        if (ReferenceEquals(left, right))
        {
            return 0;
        }

        if (left is null)
        {
            return -1;
        }

        if (right is null)
        {
            return 1;
        }

        int i = 0;
        int j = 0;

        while (i < left.Length && j < right.Length)
        {
            if (char.IsDigit(left[i]) && char.IsDigit(right[j]))
            {
                int digitCompare = CompareDigitRuns(left, ref i, right, ref j);
                if (digitCompare != 0)
                {
                    return digitCompare;
                }

                continue;
            }

            int charCompare = char.ToUpperInvariant(left[i]).CompareTo(char.ToUpperInvariant(right[j]));
            if (charCompare != 0)
            {
                return charCompare;
            }

            i++;
            j++;
        }

        return (left.Length - i).CompareTo(right.Length - j);
    }

    private static int CompareDigitRuns(string left, ref int leftIndex, string right, ref int rightIndex)
    {
        int leftRawStart = leftIndex;
        int rightRawStart = rightIndex;

        while (leftIndex < left.Length && left[leftIndex] == '0')
        {
            leftIndex++;
        }

        while (rightIndex < right.Length && right[rightIndex] == '0')
        {
            rightIndex++;
        }

        int leftSignificantStart = leftIndex;
        int rightSignificantStart = rightIndex;

        while (leftIndex < left.Length && char.IsDigit(left[leftIndex]))
        {
            leftIndex++;
        }

        while (rightIndex < right.Length && char.IsDigit(right[rightIndex]))
        {
            rightIndex++;
        }

        int leftLen = leftIndex - leftSignificantStart;
        int rightLen = rightIndex - rightSignificantStart;
        int lengthDiff = leftLen.CompareTo(rightLen);
        if (lengthDiff != 0)
        {
            return lengthDiff;
        }

        for (int offset = 0; offset < leftLen; offset++)
        {
            int digitDiff = left[leftSignificantStart + offset].CompareTo(right[rightSignificantStart + offset]);
            if (digitDiff != 0)
            {
                return digitDiff;
            }
        }

        // Tie-break identical numeric values (e.g. "01" vs "1") deterministically by raw length.
        return (leftIndex - leftRawStart).CompareTo(rightIndex - rightRawStart);
    }
}
