using System.Collections.Generic;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class SaveSlotParserTests
{
    [Fact]
    public void ParsesAndSortsValidSaveSlotFiles()
    {
        string[] files =
        [
            "/tmp/SaveData12.sav",
            "/tmp/unrelated.txt",
            "/tmp/SaveData2.sav",
            "/tmp/SaveData1.sav"
        ];

        IReadOnlyList<SaveSlotEntry> result = SaveSlotParser.ParseAndSort(files);

        Assert.Collection(
            result,
            e => Assert.Equal(new SaveSlotEntry("SaveData1.sav", 1), e),
            e => Assert.Equal(new SaveSlotEntry("SaveData2.sav", 2), e),
            e => Assert.Equal(new SaveSlotEntry("SaveData12.sav", 12), e));
    }

    [Theory]
    [InlineData("SaveData.json")]
    [InlineData("other_file_123.txt")]
    [InlineData("")]
    public void RejectsInvalidSaveSlotNames(string candidate)
    {
        Assert.False(SaveSlotParser.TryParseSlotIndex(candidate, out _));
    }
}
