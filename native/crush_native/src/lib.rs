//! C ABI exports for the hybrid Unity/C# + Rust native plugin (`crush_native`).

pub mod mesh_fracture;
pub mod natural_sort;
pub mod save_slot;

use std::cmp::Ordering;
use std::slice;
use std::str;

use mesh_fracture::{CrushSliceSummary, CrushVec3, FractureContext};

const ABI_VERSION: u32 = 1;
const STATUS_OK: i32 = 0;
const STATUS_ERR_NULL: i32 = -1;
const STATUS_ERR_INVALID_ARG: i32 = -2;
const STATUS_ERR_UTF8: i32 = -3;

/// Returns the C ABI version implemented by `crush_native`.
#[unsafe(no_mangle)]
pub extern "C" fn crush_native_abi_version() -> u32 {
    ABI_VERSION
}

/// Compares two UTF-8 byte buffers using natural numeric ordering.
/// Writes `-1`, `0`, or `1` into `out_order` and returns `0` on success.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_natural_compare_utf8(
    left_ptr: *const u8,
    left_len: usize,
    right_ptr: *const u8,
    right_len: usize,
    out_order: *mut i32,
) -> i32 {
    if out_order.is_null() || (left_len > 0 && left_ptr.is_null()) || (right_len > 0 && right_ptr.is_null()) {
        return STATUS_ERR_NULL;
    }

    let left_bytes = if left_len == 0 {
        &[]
    } else {
        unsafe { slice::from_raw_parts(left_ptr, left_len) }
    };
    let right_bytes = if right_len == 0 {
        &[]
    } else {
        unsafe { slice::from_raw_parts(right_ptr, right_len) }
    };

    let Ok(left_str) = str::from_utf8(left_bytes) else {
        return STATUS_ERR_UTF8;
    };
    let Ok(right_str) = str::from_utf8(right_bytes) else {
        return STATUS_ERR_UTF8;
    };

    let order_val = match natural_sort::natural_compare(left_str, right_str) {
        Ordering::Less => -1,
        Ordering::Equal => 0,
        Ordering::Greater => 1,
    };

    unsafe {
        *out_order = order_val;
    }
    STATUS_OK
}

/// Parses a `SaveData<N>` filename/path into `out_index`. Returns `0` on match,
/// `1` when not a valid save slot name, and negative on invalid pointer/UTF-8.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_parse_save_slot_index(
    path_ptr: *const u8,
    path_len: usize,
    out_index: *mut i32,
) -> i32 {
    if out_index.is_null() || (path_len > 0 && path_ptr.is_null()) {
        return STATUS_ERR_NULL;
    }

    let bytes = if path_len == 0 {
        &[]
    } else {
        unsafe { slice::from_raw_parts(path_ptr, path_len) }
    };
    let Ok(path_str) = str::from_utf8(bytes) else {
        return STATUS_ERR_UTF8;
    };

    match save_slot::parse_save_slot_index(path_str) {
        Some(idx) => {
            unsafe {
                *out_index = idx;
            }
            STATUS_OK
        }
        None => 1,
    }
}

/// Allocates a new opaque `FractureContext` handle. Free with `crush_fracture_ctx_free`.
#[unsafe(no_mangle)]
pub extern "C" fn crush_fracture_ctx_new() -> *mut FractureContext {
    Box::into_raw(Box::new(FractureContext::default()))
}

/// Frees a `FractureContext` handle allocated by `crush_fracture_ctx_new`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_fracture_ctx_free(ctx: *mut FractureContext) {
    if !ctx.is_null() {
        unsafe {
            drop(Box::from_raw(ctx));
        }
    }
}

/// Uploads an indexed triangle mesh into the `FractureContext`.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_fracture_set_mesh(
    ctx: *mut FractureContext,
    vertices_ptr: *const CrushVec3,
    vertex_count: usize,
    indices_ptr: *const u32,
    index_count: usize,
) -> i32 {
    if ctx.is_null()
        || (vertex_count > 0 && vertices_ptr.is_null())
        || (index_count > 0 && indices_ptr.is_null())
    {
        return STATUS_ERR_NULL;
    }

    let vertices = if vertex_count == 0 {
        &[]
    } else {
        unsafe { slice::from_raw_parts(vertices_ptr, vertex_count) }
    };
    let indices = if index_count == 0 {
        &[]
    } else {
        unsafe { slice::from_raw_parts(indices_ptr, index_count) }
    };

    let ctx_ref = unsafe { &mut *ctx };
    match ctx_ref.set_input_mesh(vertices, indices) {
        Ok(()) => STATUS_OK,
        Err(_) => STATUS_ERR_INVALID_ARG,
    }
}

/// Slices the stored mesh by a plane and writes front/back counts & centroids.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_fracture_slice_plane(
    ctx: *mut FractureContext,
    plane_origin: CrushVec3,
    plane_normal: CrushVec3,
    out_summary: *mut CrushSliceSummary,
) -> i32 {
    if ctx.is_null() || out_summary.is_null() {
        return STATUS_ERR_NULL;
    }

    let ctx_ref = unsafe { &mut *ctx };
    match ctx_ref.slice_by_plane(plane_origin, plane_normal) {
        Ok(summary) => {
            unsafe {
                *out_summary = summary;
            }
            STATUS_OK
        }
        Err(_) => STATUS_ERR_INVALID_ARG,
    }
}

/// Copies the sliced front mesh piece vertices and triangle indices into caller buffers.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_fracture_copy_front_mesh(
    ctx: *const FractureContext,
    out_vertices_ptr: *mut CrushVec3,
    out_vertex_capacity: usize,
    out_indices_ptr: *mut u32,
    out_index_capacity: usize,
) -> i32 {
    unsafe {
        copy_mesh_piece(
            ctx,
            true,
            out_vertices_ptr,
            out_vertex_capacity,
            out_indices_ptr,
            out_index_capacity,
        )
    }
}

/// Copies the sliced back mesh piece vertices and triangle indices into caller buffers.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn crush_fracture_copy_back_mesh(
    ctx: *const FractureContext,
    out_vertices_ptr: *mut CrushVec3,
    out_vertex_capacity: usize,
    out_indices_ptr: *mut u32,
    out_index_capacity: usize,
) -> i32 {
    unsafe {
        copy_mesh_piece(
            ctx,
            false,
            out_vertices_ptr,
            out_vertex_capacity,
            out_indices_ptr,
            out_index_capacity,
        )
    }
}

unsafe fn copy_mesh_piece(
    ctx: *const FractureContext,
    is_front: bool,
    out_vertices_ptr: *mut CrushVec3,
    out_vertex_capacity: usize,
    out_indices_ptr: *mut u32,
    out_index_capacity: usize,
) -> i32 {
    if ctx.is_null()
        || (out_vertex_capacity > 0 && out_vertices_ptr.is_null())
        || (out_index_capacity > 0 && out_indices_ptr.is_null())
    {
        return STATUS_ERR_NULL;
    }

    let ctx_ref = unsafe { &*ctx };
    let piece = if is_front {
        &ctx_ref.front
    } else {
        &ctx_ref.back
    };

    let out_vertices = if out_vertex_capacity == 0 {
        &mut []
    } else {
        unsafe { slice::from_raw_parts_mut(out_vertices_ptr, out_vertex_capacity) }
    };
    let out_indices = if out_index_capacity == 0 {
        &mut []
    } else {
        unsafe { slice::from_raw_parts_mut(out_indices_ptr, out_index_capacity) }
    };

    match FractureContext::copy_piece_buffers(piece, out_vertices, out_indices) {
        Ok(()) => STATUS_OK,
        Err(_) => STATUS_ERR_INVALID_ARG,
    }
}
