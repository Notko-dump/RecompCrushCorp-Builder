using System;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;

namespace RecompCrushCorp.Core;

[StructLayout(LayoutKind.Sequential)]
public readonly record struct CrushVec3(float X, float Y, float Z);

[StructLayout(LayoutKind.Sequential)]
public readonly record struct CrushSliceSummary(
    uint FrontVertexCount,
    uint FrontIndexCount,
    uint BackVertexCount,
    uint BackIndexCount,
    CrushVec3 FrontCentroid,
    CrushVec3 BackCentroid);

public sealed record CrushSliceResult(
    CrushSliceSummary Summary,
    CrushVec3[] FrontVertices,
    uint[] FrontIndices,
    CrushVec3[] BackVertices,
    uint[] BackIndices);

/// <summary>
/// SafeHandle wrapping a native Rust `FractureContext` pointer.
/// </summary>
public sealed class FractureContextHandle : SafeHandle
{
    public FractureContextHandle()
        : base(IntPtr.Zero, ownsHandle: true)
    {
    }

    public override bool IsInvalid => handle == IntPtr.Zero;

    protected override bool ReleaseHandle()
    {
        if (!IsInvalid)
        {
            NativeBridge.crush_fracture_ctx_free(handle);
            SetHandle(IntPtr.Zero);
        }

        return true;
    }
}

/// <summary>
/// Cross-platform C# P/Invoke bridge into the Rust `crush_native` shared library.
/// </summary>
public static partial class NativeBridge
{
    public const string LibraryName = "crush_native";
    private const string EnvOverrideVar = "CRUSH_NATIVE_PATH";
    private const int StatusOk = 0;
    private const int StatusNoMatch = 1;

    private static readonly object InitLock = new();
    private static bool _resolverRegistered;
    private static string? _resolvedLibraryPath;

    static NativeBridge()
    {
        EnsureResolverRegistered();
    }

    public static void EnsureResolverRegistered()
    {
        lock (InitLock)
        {
            if (_resolverRegistered)
            {
                return;
            }

            NativeLibrary.SetDllImportResolver(typeof(NativeBridge).Assembly, ResolveLibrary);
            _resolverRegistered = true;
        }
    }

    public static string? ResolvedLibraryPath => _resolvedLibraryPath;

    public static bool TryGetAbiVersion(out uint version, out string? error)
    {
        try
        {
            version = crush_native_abi_version();
            error = null;
            return true;
        }
        catch (DllNotFoundException ex)
        {
            version = 0;
            error = ex.Message;
            return false;
        }
        catch (EntryPointNotFoundException ex)
        {
            version = 0;
            error = ex.Message;
            return false;
        }
    }

    public static int CompareNaturalNative(string left, string right)
    {
        ArgumentNullException.ThrowIfNull(left);
        ArgumentNullException.ThrowIfNull(right);

        byte[] leftBytes = Encoding.UTF8.GetBytes(left);
        byte[] rightBytes = Encoding.UTF8.GetBytes(right);
        int status = crush_natural_compare_utf8(
            leftBytes,
            (nuint)leftBytes.Length,
            rightBytes,
            (nuint)rightBytes.Length,
            out int order);

        if (status != StatusOk)
        {
            throw new InvalidOperationException($"crush_natural_compare_utf8 failed with status {status}.");
        }

        return order;
    }

    public static bool TryParseSaveSlotNative(string path, out int slotIndex)
    {
        ArgumentNullException.ThrowIfNull(path);

        byte[] bytes = Encoding.UTF8.GetBytes(path);
        int status = crush_parse_save_slot_index(bytes, (nuint)bytes.Length, out slotIndex);
        return status switch
        {
            StatusOk => true,
            StatusNoMatch => false,
            _ => throw new InvalidOperationException($"crush_parse_save_slot_index failed with status {status}.")
        };
    }

    public static CrushSliceSummary SliceMeshByPlane(
        ReadOnlySpan<CrushVec3> vertices,
        ReadOnlySpan<uint> indices,
        CrushVec3 planeOrigin,
        CrushVec3 planeNormal) =>
        SliceMeshWithBuffers(vertices, indices, planeOrigin, planeNormal, copyBuffers: false).Summary;

    public static CrushSliceResult SliceMeshWithBuffers(
        ReadOnlySpan<CrushVec3> vertices,
        ReadOnlySpan<uint> indices,
        CrushVec3 planeOrigin,
        CrushVec3 planeNormal,
        bool copyBuffers = true)
    {
        using FractureContextHandle ctx = crush_fracture_ctx_new();
        if (ctx.IsInvalid)
        {
            throw new InvalidOperationException("Failed to allocate native FractureContext.");
        }

        unsafe
        {
            fixed (CrushVec3* vPtr = vertices)
            fixed (uint* iPtr = indices)
            {
                int setStatus = crush_fracture_set_mesh(
                    ctx,
                    (IntPtr)vPtr,
                    (nuint)vertices.Length,
                    (IntPtr)iPtr,
                    (nuint)indices.Length);

                if (setStatus != StatusOk)
                {
                    throw new ArgumentException($"Native mesh upload rejected with status {setStatus}.");
                }
            }
        }

        int sliceStatus = crush_fracture_slice_plane(ctx, planeOrigin, planeNormal, out CrushSliceSummary summary);
        if (sliceStatus != StatusOk)
        {
            throw new ArgumentException($"Native planar slice rejected with status {sliceStatus}.");
        }

        if (!copyBuffers)
        {
            return new CrushSliceResult(summary, [], [], [], []);
        }

        var frontVerts = new CrushVec3[summary.FrontVertexCount];
        var frontIndices = new uint[summary.FrontIndexCount];
        var backVerts = new CrushVec3[summary.BackVertexCount];
        var backIndices = new uint[summary.BackIndexCount];

        unsafe
        {
            fixed (CrushVec3* fvPtr = frontVerts)
            fixed (uint* fiPtr = frontIndices)
            {
                int copyFront = crush_fracture_copy_front_mesh(
                    ctx,
                    (IntPtr)fvPtr,
                    (nuint)frontVerts.Length,
                    (IntPtr)fiPtr,
                    (nuint)frontIndices.Length);
                if (copyFront != StatusOk)
                {
                    throw new InvalidOperationException($"crush_fracture_copy_front_mesh failed with status {copyFront}.");
                }
            }

            fixed (CrushVec3* bvPtr = backVerts)
            fixed (uint* biPtr = backIndices)
            {
                int copyBack = crush_fracture_copy_back_mesh(
                    ctx,
                    (IntPtr)bvPtr,
                    (nuint)backVerts.Length,
                    (IntPtr)biPtr,
                    (nuint)backIndices.Length);
                if (copyBack != StatusOk)
                {
                    throw new InvalidOperationException($"crush_fracture_copy_back_mesh failed with status {copyBack}.");
                }
            }
        }

        return new CrushSliceResult(summary, frontVerts, frontIndices, backVerts, backIndices);
    }

    private static IntPtr ResolveLibrary(string libraryName, Assembly assembly, DllImportSearchPath? searchPath)
    {
        if (!string.Equals(libraryName, LibraryName, StringComparison.Ordinal))
        {
            return IntPtr.Zero;
        }

        string fileName = GetPlatformLibraryFileName();

        string? envPath = Environment.GetEnvironmentVariable(EnvOverrideVar);
        if (!string.IsNullOrWhiteSpace(envPath) && File.Exists(envPath))
        {
            _resolvedLibraryPath = Path.GetFullPath(envPath);
            return NativeLibrary.Load(_resolvedLibraryPath);
        }

        string baseDirCandidate = Path.Combine(AppContext.BaseDirectory, fileName);
        if (File.Exists(baseDirCandidate))
        {
            _resolvedLibraryPath = baseDirCandidate;
            return NativeLibrary.Load(baseDirCandidate);
        }

        // Walk ancestor directories so local `dotnet test` and `dotnet run` find
        // `native/crush_native/target/{release,debug}/<lib>` without manual copying.
        DirectoryInfo? dir = new(AppContext.BaseDirectory);
        while (dir is not null)
        {
            foreach (string profile in new[] { "release", "debug" })
            {
                string candidate = Path.Combine(dir.FullName, "native", "crush_native", "target", profile, fileName);
                if (File.Exists(candidate))
                {
                    _resolvedLibraryPath = candidate;
                    return NativeLibrary.Load(candidate);
                }
            }

            dir = dir.Parent;
        }

        return NativeLibrary.Load(libraryName, assembly, searchPath);
    }

    private static string GetPlatformLibraryFileName()
    {
        if (OperatingSystem.IsWindows())
        {
            return "crush_native.dll";
        }

        if (OperatingSystem.IsMacOS())
        {
            return "libcrush_native.dylib";
        }

        return "libcrush_native.so";
    }

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial uint crush_native_abi_version();

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_natural_compare_utf8(
        [In] byte[] leftPtr,
        nuint leftLen,
        [In] byte[] rightPtr,
        nuint rightLen,
        out int outOrder);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_parse_save_slot_index(
        [In] byte[] pathPtr,
        nuint pathLen,
        out int outIndex);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial FractureContextHandle crush_fracture_ctx_new();

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial void crush_fracture_ctx_free(IntPtr ctx);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_fracture_set_mesh(
        FractureContextHandle ctx,
        IntPtr verticesPtr,
        nuint vertexCount,
        IntPtr indicesPtr,
        nuint indexCount);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_fracture_slice_plane(
        FractureContextHandle ctx,
        CrushVec3 planeOrigin,
        CrushVec3 planeNormal,
        out CrushSliceSummary outSummary);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_fracture_copy_front_mesh(
        FractureContextHandle ctx,
        IntPtr outVerticesPtr,
        nuint outVertexCapacity,
        IntPtr outIndicesPtr,
        nuint outIndexCapacity);

    [LibraryImport(LibraryName)]
    [UnmanagedCallConv(CallConvs = [typeof(System.Runtime.CompilerServices.CallConvCdecl)])]
    internal static partial int crush_fracture_copy_back_mesh(
        FractureContextHandle ctx,
        IntPtr outVerticesPtr,
        nuint outVertexCapacity,
        IntPtr outIndicesPtr,
        nuint outIndexCapacity);
}
