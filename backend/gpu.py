"""Choose physical adapters in the same DXGI index order used by DirectML."""

from __future__ import annotations

import ctypes as ct
import sys
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class Adapter:
    index: int
    vendor: int
    name: str
    memory_mb: int


class _AdapterDesc(ct.Structure):
    _fields_ = [
        ("Description", ct.c_wchar * 128),
        ("VendorId", ct.c_uint), ("DeviceId", ct.c_uint),
        ("SubSysId", ct.c_uint), ("Revision", ct.c_uint),
        ("DedicatedVideoMemory", ct.c_size_t),
        ("DedicatedSystemMemory", ct.c_size_t),
        ("SharedSystemMemory", ct.c_size_t),
        ("AdapterLuid", ct.c_uint32 * 2), ("Flags", ct.c_uint),
    ]


def dxgi_adapters() -> list[Adapter]:
    if sys.platform != "win32":
        return []

    # IDXGIFactory1::EnumAdapters1 and IDXGIAdapter1::GetDesc1.
    def method(obj, slot, *args):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
        return ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *args)(table[slot])

    def check(hr):
        if hr < 0:
            raise OSError(f"DXGI 错误 0x{hr & 0xffffffff:08X}")

    dxgi = ct.WinDLL("dxgi.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    iid = uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le
    factory = ct.c_void_p()
    check(dxgi.CreateDXGIFactory1(iid, ct.byref(factory)))
    devices = []
    try:
        enum = method(factory, 12, ct.c_uint, ct.POINTER(ct.c_void_p))
        index = 0
        while True:
            adapter = ct.c_void_p()
            hr = enum(factory, index, ct.byref(adapter))
            if hr & 0xffffffff == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                break
            check(hr)
            try:
                desc = _AdapterDesc()
                check(method(adapter, 10, ct.POINTER(_AdapterDesc))(adapter, ct.byref(desc)))
                if not desc.Flags & 2:  # DXGI_ADAPTER_FLAG_SOFTWARE
                    devices.append(Adapter(index, desc.VendorId, desc.Description,
                                           desc.DedicatedVideoMemory // (1024 * 1024)))
            finally:
                method(adapter, 2)(adapter)
            index += 1
    finally:
        method(factory, 2)(factory)
    return devices


def select_nvidia() -> Adapter | None:
    return max((gpu for gpu in dxgi_adapters() if gpu.vendor == 0x10DE),
               key=lambda gpu: gpu.memory_mb, default=None)


def select_amd() -> Adapter | None:
    return max((gpu for gpu in dxgi_adapters() if gpu.vendor == 0x1002),
               key=lambda gpu: gpu.memory_mb, default=None)


def resolve_device(request: str, cuda_available: bool, prefer_amd: bool = False) -> tuple[str, Adapter | None]:
    if request not in {"auto", "pytorch", "onnx_dml"}:
        raise ValueError("仅支持 NVIDIA CUDA 和 AMD DirectML")
    if request == "pytorch":
        if not cuda_available:
            raise RuntimeError("未检测到可用的 NVIDIA CUDA 显卡或驱动")
        return "pytorch", None
    if request == "auto" and cuda_available and not prefer_amd:
        return "pytorch", None
    amd = select_amd()
    if amd:
        return "onnx_dml", amd
    if request == "onnx_dml":
        raise RuntimeError("未检测到 AMD 显卡，无法使用 DirectML")
    if cuda_available:
        return "pytorch", None
    raise RuntimeError("需要可用的 NVIDIA CUDA 或 AMD DirectML 显卡，不支持 Intel 或纯 CPU 转写")


def _probe_dml(adapter: Adapter) -> None:
    import numpy as np
    import onnxruntime as ort
    from onnxruntime.datasets import get_example

    if "DmlExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("未安装 DirectML 运行库")
    options = ort.SessionOptions()
    options.enable_mem_pattern = False
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.add_session_config_entry("session.record_ep_graph_assignment_info", "1")
    options.log_severity_level = 3
    # Verify a real operation before recommending a multi-GB model download.
    session = ort.InferenceSession(
        get_example("mul_1.onnx"), sess_options=options, enable_fallback=0,
        providers=[("DmlExecutionProvider", {"device_id": str(adapter.index)})],
    )
    if not any(node.op_type == "Mul" for group in session.get_provider_graph_assignment_info()
               if group.ep_name == "DmlExecutionProvider" for node in group.get_nodes()):
        raise RuntimeError("DirectML 未使用显卡")
    sample = np.full((3, 2), 2, np.float32)
    result, = session.run(None, {"X": sample})
    if not np.array_equal(result, np.arange(2, 13, 2).reshape(3, 2)):
        raise RuntimeError("DirectML 自检失败")


def probe_device(prefer_amd: bool = False) -> tuple[str, Adapter | None]:
    from .cuda_runtime import cuda_runtime_available

    if not cuda_runtime_available():
        # Never import torch here, otherwise Windows locks torch_cpu.dll during in-place upgrade.
        nvidia = select_nvidia()
        amd = select_amd()
        if prefer_amd and amd:
            try:
                _probe_dml(amd)
                return "onnx_dml", amd
            except Exception as exc:
                if nvidia:
                    return "pytorch", nvidia
                raise RuntimeError(f"AMD DirectML 自检失败：{exc}") from exc
        if nvidia:
            return "pytorch", nvidia
        if amd:
            try:
                _probe_dml(amd)
                return "onnx_dml", amd
            except Exception as exc:
                raise RuntimeError(f"AMD DirectML 自检失败：{exc}") from exc
        return resolve_device("auto", False)

    import torch

    cuda = False
    try:
        if torch.cuda.is_available():
            cuda = (torch.ones(1, device="cuda:0") + 1).item() == 2
    except RuntimeError:
        pass
    backend, adapter = resolve_device("auto", cuda, prefer_amd)
    if adapter:
        try:
            _probe_dml(adapter)
        except Exception as exc:
            if cuda:
                return "pytorch", None
            raise RuntimeError(f"AMD DirectML 自检失败：{exc}") from exc
    return backend, adapter
