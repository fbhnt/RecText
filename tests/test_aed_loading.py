"""Exercise the real encoder/decoder loaders with tiny CPU checkpoints."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import torch

from backend.config import FIRERED_REPO_DIR

with patch.object(sys, "path", [str(FIRERED_REPO_DIR), *sys.path]):
    from fireredasr2s.fireredasr2.asr import FireRedAsrAed, load_fireredasr_aed_model
    from fireredasr2s.fireredlid.lid import FireRedLidAed, load_fireredlid_model


class AedLoadingTest(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(
            idim=16, odim=12, lid_odim=6, d_model=8, n_head=2, kernel_size=3,
            n_layers_enc=1, n_layers_dec=1, n_layers_lid_dec=1, pe_maxlen=16,
            sos_id=1, eos_id=2, pad_id=0, residual_dropout=0.0, dropout_rate=0.0,
        )

    def load(self, loader, state):
        package = {"args": self.args, "model_state_dict": state}
        with patch.object(torch, "load", return_value=package):
            return loader("model.pth.tar")

    def test_complete_checkpoints_reuse_storage_and_preserve_tied_weights(self):
        for cls, loader, name in (
            (FireRedAsrAed, load_fireredasr_aed_model, "decoder"),
            (FireRedLidAed, load_fireredlid_model, "lid_decoder"),
        ):
            with self.subTest(model=name):
                state = cls.from_args(self.args).state_dict()
                projection = torch.full_like(state[f"{name}.tgt_word_prj.weight"], 0.25)
                state[f"{name}.tgt_word_prj.weight"] = projection
                model = self.load(loader, state)
                decoder = getattr(model, name)
                self.assertIs(decoder.tgt_word_emb.weight, decoder.tgt_word_prj.weight)
                self.assertEqual(decoder.tgt_word_emb.weight.data_ptr(), projection.data_ptr())
                self.assertTrue(all(t.device.type == "cpu" for t in model.state_dict().values()))

    def test_partial_or_mixed_precision_checkpoints_use_initialized_parameters(self):
        state = FireRedAsrAed.from_args(self.args).state_dict()
        key = "encoder.positional_encoding.pe"
        expected = state.pop(key)
        model = self.load(load_fireredasr_aed_model, state)
        torch.testing.assert_close(model.encoder.positional_encoding.pe, expected)

        state[key] = expected.half()
        model = self.load(load_fireredasr_aed_model, state)
        torch.testing.assert_close(model.encoder.positional_encoding.pe, state[key].float())
