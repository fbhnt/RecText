# Copyright 2026 Xiaohongshu. (Author: Kaituo Xu)

from typing import List, Optional, Dict

import torch
import torch.nn as nn
import torch.nn.functional as F
from torch import Tensor


class TransformerDecoder(nn.Module):
    def __init__(
            self, sos_id, eos_id, pad_id, odim,
            n_layers, n_head, d_model,
            residual_dropout=0.1, pe_maxlen=5000):
        super().__init__()
        self.INF = 1e10
        # parameters
        self.pad_id = pad_id
        self.sos_id = sos_id
        self.eos_id = eos_id
        self.n_layers = n_layers

        # Components
        self.tgt_word_emb = nn.Embedding(odim, d_model, padding_idx=self.pad_id)
        self.positional_encoding = PositionalEncoding(d_model, max_len=pe_maxlen)
        self.dropout = nn.Dropout(residual_dropout)

        self.layer_stack = nn.ModuleList()
        for l in range(n_layers):
            block = DecoderLayer(d_model, n_head, residual_dropout)
            self.layer_stack.append(block)

        self.tgt_word_prj = nn.Linear(d_model, odim, bias=False)
        self.layer_norm_out = nn.LayerNorm(d_model)

        self.tgt_word_prj.weight = self.tgt_word_emb.weight
        self.scale = (d_model ** 0.5)

    def batch_beam_search(self, encoder_outputs, src_masks,
                   beam_size=1, nbest=1, decode_max_len=0,
                   softmax_smoothing=1.0, length_penalty=0.0, eos_penalty=1.0,
                   elm=None, elm_weight=0.0):
        B = beam_size
        N, Ti, H = encoder_outputs.size()
        device = encoder_outputs.device
        dtype = encoder_outputs.dtype
        maxlen = decode_max_len if decode_max_len > 0 else Ti
        assert eos_penalty > 0.0

        # Precompute cross-attention K/V once on (N, Ti, H), then expand to (N*B, n_head, Ti, d_k).
        # Because beam pruning only permutes within each utterance's B beams, cross K/V never need reordering.
        cross_kvs = [
            dec_layer.cross_attn.project_kv_for_beams(encoder_outputs, B)
            for dec_layer in self.layer_stack
        ]
        # Boolean cross-attention mask: (N*B, 1, 1, Ti), True = attend
        cross_mask_bool = (
            src_masks.ne(0)
            .unsqueeze(1)
            .expand(N, B, -1, Ti)
            .reshape(N * B, 1, 1, Ti)
        )

        ys = torch.full((N * B, 1), self.sos_id, dtype=torch.long, device=device)
        t_ys = ys
        confidences = torch.zeros((N * B, 1), dtype=torch.float32, device=device)
        self_kv_caches: List[Optional[tuple]] = [None] * self.n_layers

        scores = torch.tensor([0.0] + [-self.INF] * (B - 1), dtype=torch.float32, device=device)
        finished_mask_score = scores.view(1, B)
        scores = scores.repeat(N).view(N * B, 1)
        is_finished = torch.zeros((N * B, 1), dtype=torch.bool, device=device)
        stride = (B * torch.arange(N, device=device, dtype=torch.long)).view(N, 1).expand(N, B).reshape(N * B)

        # Slice positional encodings once on target dtype/device
        pe_all = self.positional_encoding.pe[:, :maxlen].to(device=device, dtype=dtype)

        if elm is not None:
            enc_for_elm = encoder_outputs.unsqueeze(1).repeat(1, B, 1, 1).view(N * B, Ti, H)
            elm_cache = elm.init_hidden(enc_for_elm, N * B)

        # Autoregressive Prediction with real Self-Attn & Cross-Attn KV-Cache
        for t in range(maxlen):
            # Embed ONLY the single current token t_ys: (N*B, 1, H)
            dec_output = self.dropout(
                self.tgt_word_emb(t_ys) * self.scale + pe_all[:, t : t + 1]
            )
            # Self-attention validity mask: (N*B, 1, 1, t+1), True = attend
            self_mask_bool = ys.ne(self.pad_id).unsqueeze(1).unsqueeze(2)

            for i, dec_layer in enumerate(self.layer_stack):
                dec_output, self_kv_caches[i] = dec_layer.forward_step(
                    dec_output,
                    cross_kvs[i],
                    self_mask_bool,
                    cross_mask_bool,
                    self_kv_cache=self_kv_caches[i],
                )

            dec_output = self.layer_norm_out(dec_output)
            t_logit = self.tgt_word_prj(dec_output[:, 0])
            t_scores = F.log_softmax(t_logit.float() / softmax_smoothing, dim=-1)

            if elm is not None and elm_weight > 0.0:
                elm_logit, elm_cache = elm.forward_model(t_ys, hidden=elm_cache)
                t_lm_scores = torch.log_softmax(elm_logit[:, -1].float(), dim=-1) * (~is_finished).float()
                t_lm_scores[:, elm.eos_id] *= 3
                t_scores = t_scores + elm_weight * t_lm_scores

            if eos_penalty != 1.0:
                t_scores[:, self.eos_id] *= eos_penalty

            t_topB_scores, t_topB_ys = torch.topk(t_scores, k=B, dim=1)
            t_topB_scores = torch.where(is_finished, finished_mask_score, t_topB_scores)
            t_topB_ys = torch.where(is_finished, self.eos_id, t_topB_ys)

            # Accumulated
            scores = scores + t_topB_scores

            # Pruning
            scores = scores.view(N, B * B)
            scores, topB_score_ids = torch.topk(scores, k=B, dim=1)
            scores = scores.view(-1, 1)

            topB_row_number_in_each_B_rows_of_ys = torch.div(topB_score_ids, B, rounding_mode="floor").view(N * B)
            topB_row_number_in_ys = topB_row_number_in_each_B_rows_of_ys + stride

            # Update ys
            ys = ys.index_select(0, topB_row_number_in_ys)
            t_ys = torch.gather(t_topB_ys.view(N, B * B), dim=1, index=topB_score_ids).view(N * B, 1)
            ys = torch.cat((ys, t_ys), dim=1)

            # Update confidences
            confidences = confidences.index_select(0, topB_row_number_in_ys)
            t_confidences = torch.gather(t_topB_scores.view(N, B * B), dim=1, index=topB_score_ids).view(N * B, 1)
            t_confidences = torch.clamp(torch.exp(t_confidences), 0.0, 1.0)
            confidences = torch.cat((confidences, t_confidences), dim=1)

            # Reorder self-attention KV caches according to surviving beams
            for i in range(self.n_layers):
                ck, cv = self_kv_caches[i]
                self_kv_caches[i] = (
                    ck.index_select(0, topB_row_number_in_ys),
                    cv.index_select(0, topB_row_number_in_ys),
                )
            if elm is not None and elm_weight > 0.0:
                elm_cache = (
                    elm_cache[0].index_select(1, topB_row_number_in_ys),
                    elm_cache[1].index_select(1, topB_row_number_in_ys),
                )

            # Update finished state
            is_finished = t_ys.eq(self.eos_id)
            if is_finished.all().item():
                break

        # Length penalty (follow GNMT)
        scores = scores.view(N, B)
        ys = ys.view(N, B, -1)
        ys_lengths = self.get_ys_lengths(ys)
        if length_penalty > 0.0:
            penalty = torch.pow((5 + ys_lengths.float()) / (5.0 + 1), length_penalty)
            scores /= penalty
        nbest_scores, nbest_ids = torch.topk(scores, k=int(nbest), dim=1)
        nbest_scores = -1.0 * nbest_scores
        index = nbest_ids + B * torch.arange(N, device=device, dtype=torch.long).view(N, 1)
        nbest_ys = ys.view(N * B, -1)[index.view(-1)]
        nbest_ys = nbest_ys.view(N, nbest_ids.size(1), -1)
        nbest_ys_lengths = ys_lengths.view(N * B)[index.view(-1)].view(N, -1)
        nbest_confidences = confidences.view(N * B, -1)[index.view(-1)].view(N, nbest_ids.size(1), -1)

        # result
        nbest_hyps: List[List[Dict[str, Tensor]]] = []
        for n in range(N):
            n_nbest_hyps: List[Dict[str, Tensor]] = []
            for i, score in enumerate(nbest_scores[n]):
                confidence = nbest_confidences[n, i, 1:nbest_ys_lengths[n, i]]
                confidence = confidence.mean()
                new_hyp = {
                    "yseq": nbest_ys[n, i, 1:nbest_ys_lengths[n, i]],
                    "confidence": confidence
                }
                n_nbest_hyps.append(new_hyp)
            nbest_hyps.append(n_nbest_hyps)
        return nbest_hyps

    def ignored_target_position_is_0(self, padded_targets, ignore_id):
        mask = torch.ne(padded_targets, ignore_id)
        mask = mask.unsqueeze(dim=1)
        T = padded_targets.size(-1)
        upper_tri_0_mask = self.upper_triangular_is_0(T).unsqueeze(0).to(mask.dtype)
        upper_tri_0_mask = upper_tri_0_mask.to(mask.dtype).to(mask.device)
        return mask.to(torch.uint8) & upper_tri_0_mask.to(torch.uint8)

    def upper_triangular_is_0(self, size):
        ones = torch.ones(size, size)
        tri_left_ones = torch.tril(ones)
        return tri_left_ones.to(torch.uint8)

    def set_finished_beam_score_to_zero(self, scores, is_finished):
        NB, B = scores.size()
        is_finished = is_finished.float()
        mask_score = torch.tensor([0.0] + [-self.INF]*(B-1)).float().to(scores.device)
        mask_score = mask_score.view(1, B).repeat(NB, 1)
        return scores * (1 - is_finished) + mask_score * is_finished

    def set_finished_beam_y_to_eos(self, ys, is_finished):
        is_finished = is_finished.long()
        return ys * (1 - is_finished) + self.eos_id * is_finished

    def get_ys_lengths(self, ys):
        N, B, Tmax = ys.size()
        ys_lengths = torch.sum(torch.ne(ys, self.eos_id), dim=-1)
        return ys_lengths.int()



class DecoderLayer(nn.Module):
    def __init__(self, d_model, n_head, dropout):
        super().__init__()
        self.self_attn_norm = nn.LayerNorm(d_model)
        self.self_attn = DecoderMultiHeadAttention(d_model, n_head, dropout)

        self.cross_attn_norm = nn.LayerNorm(d_model)
        self.cross_attn = DecoderMultiHeadAttention(d_model, n_head, dropout)

        self.mlp_norm = nn.LayerNorm(d_model)
        self.mlp = PositionwiseFeedForward(d_model, d_model*4, dropout)

    def forward(self, dec_input, enc_output, self_attn_mask, cross_attn_mask,
                cache=None):
        x = dec_input
        residual = x
        x = self.self_attn_norm(x)
        if cache is not None:
            xq = x[:, -1:, :]
            residual = residual[:, -1:, :]
            self_attn_mask = self_attn_mask[:, -1:, :]
        else:
            xq = x
        x = self.self_attn(xq, x, x, mask=self_attn_mask)
        x = residual + x

        residual = x
        x = self.cross_attn_norm(x)
        x = self.cross_attn(x, enc_output, enc_output, mask=cross_attn_mask)
        x = residual + x

        residual = x
        x = self.mlp_norm(x)
        x = residual + self.mlp(x)

        if cache is not None:
            x = torch.cat([cache, x], dim=1)

        return x

    def forward_step(self, dec_input, cross_kv, self_mask_bool, cross_mask_bool,
                     self_kv_cache=None):
        """Single-step autoregressive decode using cached Self-Attn and Cross-Attn K/V."""
        residual = dec_input
        x = self.self_attn_norm(dec_input)
        x, new_self_kv = self.self_attn.forward_self_cached(x, self_kv_cache, mask_bool=self_mask_bool)
        x = residual + x

        residual = x
        x = self.cross_attn_norm(x)
        x = self.cross_attn.forward_cross_cached(x, cross_kv, mask_bool=cross_mask_bool)
        x = residual + x

        residual = x
        x = self.mlp_norm(x)
        x = residual + self.mlp(x)
        return x, new_self_kv


class DecoderMultiHeadAttention(nn.Module):
    def __init__(self, d_model, n_head, dropout=0.1):
        super().__init__()
        self.d_model = d_model
        self.n_head = n_head
        self.d_k = d_model // n_head

        self.w_qs = nn.Linear(d_model, n_head * self.d_k)
        self.w_ks = nn.Linear(d_model, n_head * self.d_k, bias=False)
        self.w_vs = nn.Linear(d_model, n_head * self.d_k)

        self.attention = DecoderScaledDotProductAttention(
            temperature=self.d_k ** 0.5)
        self.fc = nn.Linear(n_head * self.d_k, d_model)
        self.dropout = nn.Dropout(dropout)

    def forward(self, q, k, v, mask=None):
        bs = q.size(0)

        q = self.w_qs(q).view(bs, -1, self.n_head, self.d_k)
        k = self.w_ks(k).view(bs, -1, self.n_head, self.d_k)
        v = self.w_vs(v).view(bs, -1, self.n_head, self.d_k)
        q = q.transpose(1, 2)
        k = k.transpose(1, 2)
        v = v.transpose(1, 2)

        if mask is not None:
            mask = mask.unsqueeze(1)

        output = self.attention(q, k, v, mask=mask)

        output = output.transpose(1, 2).contiguous().view(bs, -1, self.d_model)
        output = self.fc(output)
        output = self.dropout(output)

        return output

    def project_kv_for_beams(self, enc_output, beam_size):
        N, Ti, _ = enc_output.size()
        k = self.w_ks(enc_output).view(N, Ti, self.n_head, self.d_k).transpose(1, 2)
        v = self.w_vs(enc_output).view(N, Ti, self.n_head, self.d_k).transpose(1, 2)
        if beam_size > 1:
            k = k.unsqueeze(1).expand(N, beam_size, self.n_head, Ti, self.d_k).reshape(N * beam_size, self.n_head, Ti, self.d_k)
            v = v.unsqueeze(1).expand(N, beam_size, self.n_head, Ti, self.d_k).reshape(N * beam_size, self.n_head, Ti, self.d_k)
        return k, v

    def forward_self_cached(self, x_step, kv_cache=None, mask_bool=None):
        bs = x_step.size(0)
        q = self.w_qs(x_step).view(bs, 1, self.n_head, self.d_k).transpose(1, 2)
        k = self.w_ks(x_step).view(bs, 1, self.n_head, self.d_k).transpose(1, 2)
        v = self.w_vs(x_step).view(bs, 1, self.n_head, self.d_k).transpose(1, 2)
        if kv_cache is not None:
            prev_k, prev_v = kv_cache
            k = torch.cat([prev_k, k], dim=2)
            v = torch.cat([prev_v, v], dim=2)
        output = F.scaled_dot_product_attention(q, k, v, attn_mask=mask_bool)
        output = output.transpose(1, 2).contiguous().view(bs, 1, self.d_model)
        output = self.dropout(self.fc(output))
        return output, (k, v)

    def forward_cross_cached(self, x_step, cross_kv, mask_bool=None):
        bs = x_step.size(0)
        k, v = cross_kv
        q = self.w_qs(x_step).view(bs, 1, self.n_head, self.d_k).transpose(1, 2)
        output = F.scaled_dot_product_attention(q, k, v, attn_mask=mask_bool)
        output = output.transpose(1, 2).contiguous().view(bs, 1, self.d_model)
        output = self.dropout(self.fc(output))
        return output


class DecoderScaledDotProductAttention(nn.Module):
    def __init__(self, temperature):
        super().__init__()
        self.temperature = temperature
        self.INF = float("inf")

    def forward(self, q, k, v, mask=None):
        if mask is not None:
            attn_mask = mask.ne(0)
            return F.scaled_dot_product_attention(q, k, v, attn_mask=attn_mask)
        return F.scaled_dot_product_attention(q, k, v)


class PositionwiseFeedForward(nn.Module):
    def __init__(self, d_model, d_ff, dropout=0.1):
        super().__init__()
        self.w_1 = nn.Linear(d_model, d_ff)
        self.act = nn.GELU()
        self.w_2 = nn.Linear(d_ff, d_model)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x):
        output = self.w_2(self.act(self.w_1(x)))
        output = self.dropout(output)
        return output


class PositionalEncoding(nn.Module):
    def __init__(self, d_model, max_len=5000):
        super().__init__()
        assert d_model % 2 == 0
        pe = torch.zeros(max_len, d_model, requires_grad=False)
        position = torch.arange(0, max_len).unsqueeze(1).float()
        div_term = torch.exp(torch.arange(0, d_model, 2).float() *
                             -(torch.log(torch.tensor(10000.0))/d_model))
        pe[:, 0::2] = torch.sin(position * div_term)
        pe[:, 1::2] = torch.cos(position * div_term)
        pe = pe.unsqueeze(0)
        self.register_buffer('pe', pe)

    def forward(self, x):
        length = x.size(1)
        return self.pe[:, :length].clone().detach()
