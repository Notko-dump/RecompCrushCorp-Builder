using System.Linq;
using RecompCrushCorp.Core;
using Xunit;

namespace RecompCrushCorp.Tests;

public sealed class NativeBridgeTests
{
    [Fact]
    public void LoadsRustNativeLibraryAndReportsAbiVersion()
    {
        bool ok = NativeBridge.TryGetAbiVersion(out uint version, out string? error);

        Assert.True(ok, $"Expected crush_native to load, but failed: {error}");
        Assert.Equal(1u, version);
    }

    [Fact]
    public void RustNaturalCompareMatchesManagedComparer()
    {
        string[] inputs = ["SaveData10.json", "SaveData2.json", "SaveData1.json", "SaveData0.json"];

        string[] managedSorted = inputs.OrderBy(x => x, NaturalSortComparer.Instance).ToArray();
        string[] nativeSorted = inputs.OrderBy(x => x, Comparer<string>.Create(NativeBridge.CompareNaturalNative)).ToArray();

        Assert.Equal(managedSorted, nativeSorted);
    }

    [Fact]
    public void RustSaveSlotParserMatchesManagedBehavior()
    {
        Assert.True(NativeBridge.TryParseSaveSlotNative("/saves/SaveData14.sav", out int index));
        Assert.Equal(14, index);
        Assert.False(NativeBridge.TryParseSaveSlotNative("settings.json", out _));
    }

    [Fact]
    public void RustPlanarSlicerSplitsUnitCubeIntoTwoHalves()
    {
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

        CrushSliceResult result = NativeBridge.SliceMeshWithBuffers(
            vertices,
            indices,
            new CrushVec3(0f, 0f, 0f),
            new CrushVec3(0f, 1f, 0f));

        Assert.True(result.Summary.FrontIndexCount > 0);
        Assert.True(result.Summary.BackIndexCount > 0);
        Assert.True(result.Summary.FrontCentroid.Y > 0f);
        Assert.True(result.Summary.BackCentroid.Y < 0f);
        Assert.Equal((int)result.Summary.FrontVertexCount, result.FrontVertices.Length);
        Assert.Equal((int)result.Summary.BackVertexCount, result.BackVertices.Length);
        Assert.All(result.FrontVertices, v => Assert.True(v.Y >= -1e-5f));
        Assert.All(result.BackVertices, v => Assert.True(v.Y <= 1e-5f));
    }
}
