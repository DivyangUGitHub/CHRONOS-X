"""Small CPU-sized versions of four published architectures, written for this project.

Every network maps past [batch, lookback, past_features] and known-future
[batch, horizon, future_features] to quantiles [batch, horizon, n_quantiles]. Past feature 0 is the
normalized target and feature 1 its observed mask. These follow the papers' structure but are reduced
in width and depth, so results say nothing about the full-size published models.

- LSTM encoder (Hochreiter & Schmidhuber, 1997) with a direct multi-horizon head.
- N-BEATS generic stacks (Oreshkin et al., 2020): doubly residual fully connected blocks.
- Temporal Fusion Transformer (Lim et al., 2021): variable selection, LSTM, gated attention.
- PatchTST (Nie et al., 2023): instance-normalized patches through a transformer encoder.
"""

import torch
from torch import Tensor, nn


class LSTMNet(nn.Module):
    def __init__(self, lookback: int, horizon: int, past: int, future: int, q: int, dim: int = 32):
        super().__init__()
        self.encoder = nn.LSTM(past, dim, batch_first=True)
        self.head = nn.Sequential(nn.Linear(dim + future, dim), nn.ReLU(), nn.Linear(dim, q))
        self.lead = nn.Parameter(torch.zeros(horizon, dim))

    def forward(self, past: Tensor, future: Tensor) -> Tensor:
        _, (h, _) = self.encoder(past)
        context = h[-1][:, None, :] + self.lead[None, : future.shape[1]]
        return self.head(torch.cat([context, future], dim=-1))


class NBeatsNet(nn.Module):
    def __init__(self, lookback: int, horizon: int, past: int, future: int, q: int,
                 width: int = 64, blocks: int = 4, theta: int = 16):  # fmt: skip
        super().__init__()
        self.lookback, self.horizon, self.q = lookback, horizon, q
        self.trunks = nn.ModuleList(
            nn.Sequential(nn.Linear(lookback, width), nn.ReLU(), nn.Linear(width, width), nn.ReLU())
            for _ in range(blocks)
        )
        self.back = nn.ModuleList(
            nn.Sequential(nn.Linear(width, theta), nn.Linear(theta, lookback))
            for _ in range(blocks)
        )
        self.fore = nn.ModuleList(
            nn.Sequential(nn.Linear(width, theta), nn.Linear(theta, horizon * q))
            for _ in range(blocks)
        )

    def forward(self, past: Tensor, future: Tensor) -> Tensor:
        residual = past[:, :, 0]
        out = torch.zeros(len(past), self.horizon * self.q)
        for trunk, back, fore in zip(self.trunks, self.back, self.fore, strict=True):
            h = trunk(residual)
            residual = residual - back(h)
            out = out + fore(h)
        return out.view(-1, self.horizon, self.q)


class GRN(nn.Module):
    """Gated residual network: the TFT building block."""

    def __init__(self, dim_in: int, dim: int, dim_out: int | None = None):
        super().__init__()
        dim_out = dim_out or dim
        self.a, self.b = nn.Linear(dim_in, dim), nn.Linear(dim, dim)
        self.gate = nn.Linear(dim, 2 * dim_out)
        self.skip = nn.Linear(dim_in, dim_out) if dim_in != dim_out else nn.Identity()
        self.norm = nn.LayerNorm(dim_out)

    def forward(self, x: Tensor) -> Tensor:
        h = self.b(nn.functional.elu(self.a(x)))
        return self.norm(self.skip(x) + nn.functional.glu(self.gate(h), dim=-1))


class VariableSelection(nn.Module):
    def __init__(self, n_vars: int, dim: int):
        super().__init__()
        self.embed = nn.ModuleList(nn.Linear(1, dim) for _ in range(n_vars))
        self.weights = GRN(n_vars * dim, dim, n_vars)

    def forward(self, x: Tensor) -> Tensor:
        e = torch.stack([f(x[..., i : i + 1]) for i, f in enumerate(self.embed)], dim=-2)
        w = torch.softmax(self.weights(e.flatten(-2)), dim=-1)
        return (e * w[..., None]).sum(dim=-2)


class TFTNet(nn.Module):
    def __init__(self, lookback: int, horizon: int, past: int, future: int, q: int, dim: int = 24,
                 heads: int = 2):  # fmt: skip
        super().__init__()
        self.lookback = lookback
        self.vs_past, self.vs_future = VariableSelection(past, dim), VariableSelection(future, dim)
        self.enc = nn.LSTM(dim, dim, batch_first=True)
        self.dec = nn.LSTM(dim, dim, batch_first=True)
        self.lstm_gate, self.enrich = GRN(dim, dim), GRN(dim, dim)
        self.attn = nn.MultiheadAttention(dim, heads, batch_first=True)
        self.attn_gate, self.out = GRN(dim, dim), nn.Linear(dim, q)

    def forward(self, past: Tensor, future: Tensor) -> Tensor:
        p, f = self.vs_past(past), self.vs_future(future)
        enc, state = self.enc(p)
        dec, _ = self.dec(f, state)
        seq = self.enrich(self.lstm_gate(torch.cat([enc, dec], dim=1)) + torch.cat([p, f], dim=1))
        n = seq.shape[1]
        causal = torch.triu(torch.ones(n, n, dtype=torch.bool), diagonal=1)[self.lookback :]
        att, _ = self.attn(seq[:, self.lookback :], seq, seq, attn_mask=causal, need_weights=False)
        return self.out(self.attn_gate(att + seq[:, self.lookback :]))


class PatchTSTNet(nn.Module):
    def __init__(self, lookback: int, horizon: int, past: int, future: int, q: int, dim: int = 32,
                 patch: int = 14, stride: int = 7, heads: int = 4, layers: int = 2):  # fmt: skip
        super().__init__()
        self.patch, self.stride, self.horizon, self.q = patch, stride, horizon, q
        n = (lookback - patch) // stride + 1
        self.embed, self.position = nn.Linear(patch, dim), nn.Parameter(torch.zeros(n, dim))
        layer = nn.TransformerEncoderLayer(dim, heads, 2 * dim, 0.1, batch_first=True)
        self.encoder = nn.TransformerEncoder(layer, layers, enable_nested_tensor=False)
        self.head = nn.Linear(n * dim, horizon * q)

    def forward(self, past: Tensor, future: Tensor) -> Tensor:
        x = past[:, :, 0]
        mean, std = x.mean(1, keepdim=True), x.std(1, keepdim=True) + 1e-3
        z = self.embed(((x - mean) / std).unfold(1, self.patch, self.stride)) + self.position
        out = self.head(self.encoder(z).flatten(1))
        return (out * std + mean).view(-1, self.horizon, self.q)


NETWORKS: dict[str, type[nn.Module]] = {
    "lstm": LSTMNet,
    "nbeats": NBeatsNet,
    "tft": TFTNet,
    "patchtst": PatchTSTNet,
}
