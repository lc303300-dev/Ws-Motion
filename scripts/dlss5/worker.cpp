// Optional single-pass, offline D3D12 adapter. Uses the OpenNR direct interface.
// Wire format: one packed RGBA8 frame followed by backward RG32F pixel motion.
// --passes-v1 inserts reversed device depth (R32F) between color and motion.
// Emit RGBA8 in the same orientation. MotionForge restores straight alpha.
#include <fcntl.h>
#include <io.h>
#include <cstdio>
#include <windows.h>
#include <wrl/client.h>
#include <dxgi1_6.h>
#include <iostream>
#include "neural_rendering_direct.hpp"
namespace nr = renodx::utils::dlss::neural_rendering;
namespace api = nr::direct;
using namespace Microsoft::WRL;
using namespace std;
void fail(const char *tag, unsigned value = 0) {
  cerr << tag << " 0x" << hex << value << endl;
  exit(2);
}
void ck(HRESULT h) {
  if (FAILED(h))
    fail("D3D12", h);
}
void check(bool b, const char *label) {
  auto s = api::CopyStatus();
  cerr << label << " ok=" << b << " result=0x" << hex << s.last_result << dec
       << " evals=" << s.evaluation_count << endl;
  if (!b)
    fail(label, s.last_result);
}
int wmain(int argc, wchar_t **argv) {
  const bool passes = argc == 6 && wcscmp(argv[5], L"--passes-v1") == 0;
  const bool preview = argc == 7 && wcscmp(argv[5], L"--preview-v1") == 0;
  if (argc != 5 && !passes && !preview)
    fail("args");
  _setmode(_fileno(stdin), _O_BINARY);
  _setmode(_fileno(stdout), _O_BINARY);
  SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
  const UINT w = _wtoi(argv[2]), h = _wtoi(argv[3]), n = _wtoi(argv[4]);
  if (w < 64 || h < 64 || w > 4096 || h > 4096 || !n)
    fail("size");
  // Studio owns one input/output RGBA surface plus full-resolution RG32F motion.
  // A request and its reply form the fence for reusing the shared mapping.
  BYTE *shared = nullptr;
  if (preview) {
    HANDLE mapping = OpenFileMappingW(FILE_MAP_ALL_ACCESS, FALSE, argv[6]);
    if (!mapping) fail("preview mapping");
    shared = static_cast<BYTE *>(MapViewOfFile(mapping, FILE_MAP_ALL_ACCESS, 0, 0, size_t(w)*h*12));
    CloseHandle(mapping);
    if (!shared) fail("preview view");
  }
  ComPtr<IDXGIFactory6> factory;
  ck(CreateDXGIFactory1(IID_PPV_ARGS(&factory)));
  ComPtr<IDXGIAdapter1> adapter;
  for (UINT i = 0;; i++) {
    ck(factory->EnumAdapterByGpuPreference(i, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, IID_PPV_ARGS(&adapter)));
    DXGI_ADAPTER_DESC1 desc;
    ck(adapter->GetDesc1(&desc));
    if (desc.VendorId == 0x10de)
      break;
    adapter.Reset();
  }
  ComPtr<ID3D12Device> dev;
  ck(D3D12CreateDevice(adapter.Get(), D3D_FEATURE_LEVEL_12_0, IID_PPV_ARGS(&dev)));
  D3D12_COMMAND_QUEUE_DESC q = {};
  ComPtr<ID3D12CommandQueue> queue;
  ck(dev->CreateCommandQueue(&q, IID_PPV_ARGS(&queue)));
  ComPtr<ID3D12CommandAllocator> alloc;
  ck(dev->CreateCommandAllocator(q.Type, IID_PPV_ARGS(&alloc)));
  ComPtr<ID3D12GraphicsCommandList> cmd;
  ck(dev->CreateCommandList(0, q.Type, alloc.Get(), nullptr, IID_PPV_ARGS(&cmd)));
  ComPtr<ID3D12Fence> fence;
  ck(dev->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence)));
  HANDLE event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
  api::ParameterProviderConfig config;
  config.application_data_path = filesystem::current_path();
  config.load_if_missing = true;
  if (auto v = _wgetenv(L"BENCH_NGX_CORE"))
    config.module_path = v;
  api::ConfigureParameterProvider(config);
  check(api::Attach(argv[1]), "attach");
  check(api::BindDevice(dev.Get()), "bind");
  nr::Options opts;
  opts.mode = nr::Mode::ON;
  opts.render_preset = 0;
  opts.style = 0;
  opts.intensity = 1.6f;
  opts.local_tone_strength = 1.f;
  opts.local_structure_strength = 1.f;
  opts.skin_structure_strength = 1.f;
  opts.auto_mask = sl::Boolean::eFalse;
  api::SetOptions(opts);
  api::SetUiCorrection(false);
  struct Plane {
    ComPtr<ID3D12Resource> image, buffer;
    D3D12_PLACED_SUBRESOURCE_FOOTPRINT fp;
    UINT row;
    D3D12_RESOURCE_STATES state;
  };
  constexpr auto dst = D3D12_RESOURCE_STATE_COPY_DEST, src = D3D12_RESOURCE_STATE_COPY_SOURCE,
                 srv = D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE,
                 uav = D3D12_RESOURCE_STATE_UNORDERED_ACCESS;
  auto plane = [&](DXGI_FORMAT f, UINT pixel, bool output = false) {
    Plane p = {};
    p.row = w * pixel;
    p.state = output ? uav : dst;
    D3D12_HEAP_PROPERTIES heap = {D3D12_HEAP_TYPE_DEFAULT};
    D3D12_RESOURCE_DESC d = {D3D12_RESOURCE_DIMENSION_TEXTURE2D,
                             0,
                             w,
                             h,
                             1,
                             1,
                             f,
                             {1, 0},
                             D3D12_TEXTURE_LAYOUT_UNKNOWN,
                             output ? D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS : D3D12_RESOURCE_FLAG_NONE};
    ck(dev->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &d, p.state, nullptr,
                                    IID_PPV_ARGS(&p.image)));
    UINT64 bytes;
    dev->GetCopyableFootprints(&d, 0, 1, 0, &p.fp, nullptr, nullptr, &bytes);
    heap.Type = output ? D3D12_HEAP_TYPE_READBACK : D3D12_HEAP_TYPE_UPLOAD;
    d = {D3D12_RESOURCE_DIMENSION_BUFFER,
         0,
         bytes,
         1,
         1,
         1,
         DXGI_FORMAT_UNKNOWN,
         {1, 0},
         D3D12_TEXTURE_LAYOUT_ROW_MAJOR,
         D3D12_RESOURCE_FLAG_NONE};
    ck(dev->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &d,
                                    output ? dst : D3D12_RESOURCE_STATE_GENERIC_READ, nullptr,
                                    IID_PPV_ARGS(&p.buffer)));
    return p;
  };
  auto color = plane(DXGI_FORMAT_R8G8B8A8_UNORM, 4), depth = plane(DXGI_FORMAT_R32_FLOAT, 4),
       motion = plane(DXGI_FORMAT_R32G32_FLOAT, 8);
  auto out = plane(DXGI_FORMAT_R8G8B8A8_UNORM, 4, true);
  auto transition = [&](Plane &p, D3D12_RESOURCE_STATES next) {
    if (p.state == next)
      return;
    D3D12_RESOURCE_BARRIER b = {};
    b.Transition = {p.image.Get(), 0, p.state, next};
    cmd->ResourceBarrier(1, &b);
    p.state = next;
  };
  auto copy = [&](Plane &p, bool read) {
    D3D12_TEXTURE_COPY_LOCATION a = {}, b = {};
    a.pResource = p.image.Get();
    a.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    b.pResource = p.buffer.Get();
    b.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
    b.PlacedFootprint = p.fp;
    if (read)
      cmd->CopyTextureRegion(&b, 0, 0, 0, &a, nullptr);
    else
      cmd->CopyTextureRegion(&a, 0, 0, 0, &b, nullptr);
  };
  for (UINT i = 0; i < n; i++) {
    bool reset = i == 0;
    if (preview) {
      struct Request { UINT reset, preset, style; float intensity, tone, structure; } request;
      if (fread(&request, sizeof(request), 1, stdin) != 1) return 0;
      reset |= request.reset != 0;
      opts.render_preset = request.preset;
      opts.style = request.style;
      opts.intensity = request.intensity;
      opts.local_tone_strength = request.tone;
      opts.local_structure_strength = request.structure;
      api::SetOptions(opts);
    }
    if (i) {
      ck(alloc->Reset());
      ck(cmd->Reset(alloc.Get(), nullptr));
    }
    auto upload = [&](Plane &p, bool zero = false) {
      char *data = nullptr;
      ck(p.buffer->Map(0, nullptr, (void **)&data));
      const size_t pitch = p.fp.Footprint.RowPitch;
      if (zero)
        memset(data, 0, pitch * (h - 1) + p.row);
      else if (preview) {
        const BYTE *input = shared + (&p == &motion ? size_t(w)*h*4 : 0);
        for (UINT y = 0; y < h; y++)
          memcpy(data + y*pitch, input + y*p.row, p.row);
      } else if (pitch == p.row) {
        if (fread(data, p.row, h, stdin) != h)
          fail("frame");
      } else {
        for (UINT y = 0; y < h; y++) {
          if (fread(data + y * pitch, 1, p.row, stdin) != p.row)
            fail("row");
        }
      }
      p.buffer->Unmap(0, nullptr);
      transition(p, dst);
      copy(p, false);
      transition(p, srv);
    };
    upload(color);
    if (passes)
      upload(depth);
    else if (i == 0)
      upload(depth, true);
    upload(motion);
    transition(out, uav);
    api::Submission sub = {};
    sub.command_list = cmd.Get();
    sub.input = color.image.Get();
    sub.output = out.image.Get();
    sub.depth = depth.image.Get();
    sub.motion = motion.image.Get();
    sub.width = w;
    sub.height = h;
    sub.reset = reset;
    sub.output_state = uav;
    sub.depth_inverted = true;
    if (!api::Evaluate(sub))
      fail("evaluate", api::CopyStatus().last_result);
    transition(out, src);
    copy(out, true);
    ck(cmd->Close());
    ID3D12CommandList *lists[] = {cmd.Get()};
    queue->ExecuteCommandLists(1, lists);
    ck(queue->Signal(fence.Get(), i + 1));
    ck(fence->SetEventOnCompletion(i + 1, event));
    if (WaitForSingleObject(event, 30000) != WAIT_OBJECT_0)
      fail("timeout");
    ck(dev->GetDeviceRemovedReason());
    char *data;
    ck(out.buffer->Map(0, nullptr, (void **)&data));
    for (UINT y = 0; y < h; y++) {
      if (preview)
        memcpy(shared + size_t(y)*out.row, data + size_t(y)*out.fp.Footprint.RowPitch, out.row);
      else if (fwrite(data + size_t(y) * out.fp.Footprint.RowPitch, 1, out.row, stdout) != out.row)
        fail("write");
    }
    out.buffer->Unmap(0, nullptr);
    if (preview && putchar(1) == EOF) fail("preview reply");
    if (fflush(stdout))
      fail("flush");
  }
  cmd.Reset();
  alloc.Reset();
  queue.Reset();
  fence.Reset();
  CloseHandle(event);
  // Single-process offline worker. Leave DLL lifetime to the OS on process exit.
  {
    scoped_lock lock(api::runtime.mutex);
    if (api::runtime.evaluation_count != n)
      fail("frame count");
    if (!api::ReleaseResourcesLocked())
      fail("release");
    api::ReleasePrivateOutputsLocked();
  }
  cerr << "done" << endl;
}
