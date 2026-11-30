using System.Linq;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class NaturalSortComparerTests
{
    [Fact]
    public void SortsNumericSuffixesNaturally()
    {
        string[] input = ["SaveData10.json", "SaveData2.json", "SaveData1.json", "SaveData0.json"];
        string[] sorted = input.OrderBy(x => x, NaturalSortComparer.Instance).ToArray();

        Assert.Equal(["SaveData0.json", "SaveData1.json", "SaveData2.json", "SaveData10.json"], sorted);
    }

    [Fact]
    public void ComparesCaseInsensitivelyAndHandlesZeroPadding()
    {
        string[] input = ["slot_10", "Slot_2", "slot_01", "slot_1"];
        string[] sorted = input.OrderBy(x => x, NaturalSortComparer.Instance).ToArray();

        Assert.Equal(["slot_1", "slot_01", "Slot_2", "slot_10"], sorted);
    }

    [Fact]
    public void HandlesNullInputsDeterministically()
    {
        Assert.Equal(0, NaturalSortComparer.Instance.Compare(null, null));
        Assert.True(NaturalSortComparer.Instance.Compare(null, "a") < 0);
        Assert.True(NaturalSortComparer.Instance.Compare("a", null) > 0);
    }
}
