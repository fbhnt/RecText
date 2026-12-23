"""Shared checkpoint loading for the ASR and language ID encoder-decoders."""

import torch


def load_aed_model(model_path, model_cls, decoder_name):
    try:
        package = torch.load(model_path, map_location="cpu", weights_only=False, mmap=True)
    except TypeError:
        package = torch.load(model_path, map_location="cpu", weights_only=False)
    else:
        # Build shapes only. Initializing billions of weights just to overwrite
        # them costs more than reading the checkpoint on a warm startup.
        with torch.device("meta"):
            model = model_cls.from_args(package["args"])
        state = package["model_state_dict"]
        if all(key in state and state[key].dtype == tensor.dtype
               for key, tensor in model.state_dict().items()):
            model.load_state_dict(state, strict=False, assign=True)
            # assign replaces both Parameter objects. In the original copy-based
            # loader the projection was loaded last into their shared weight.
            decoder = getattr(model, decoder_name)
            decoder.tgt_word_emb.weight = decoder.tgt_word_prj.weight
            return model

    # Partial checkpoints need real initial values; copying also casts dtypes.
    model = model_cls.from_args(package["args"])
    model.load_state_dict(package["model_state_dict"], strict=False)
    return model
