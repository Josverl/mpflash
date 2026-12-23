# fmt: off

import pytest


# mpflash APIs
# =================

def test_api_logging():
    ## logging
    # fmt: off
    from mpflash.logger import log
    from mpflash.logger import set_loglevel

    assert callable(set_loglevel)
    # fmt: on

def test_api_versions():
    ## versions
    # fmt : off
    from mpflash.versions import OLDEST_VERSION
    from mpflash.versions import SET_PREVIEW
    from mpflash.versions import V_PREVIEW
    from mpflash.versions import micropython_versions
    from mpflash.versions import clean_version
    from mpflash.versions import checkedout_version
    from mpflash.versions import get_preview_mp_version
    from mpflash.versions import get_stable_mp_version

    assert callable(micropython_versions)
    assert callable(clean_version)
    assert callable(checkedout_version)
    assert callable(get_preview_mp_version)
    assert callable(get_stable_mp_version)
    # fmt : on

def test_api_mpflash():
    ## mpflash core
    # fmt : off
    from mpflash.connected import list_mcus
    from mpflash.list import show_mcus
    
    assert callable(list_mcus)
    assert callable(show_mcus)
    # fmt : on

def test_api_mpremoteboard():
    ## mpremoteboard
    # fmt : off
    from mpremoteboard import MPRemoteBoard
    from mpflash.remote_board import MPFRemoteBoard

    # fmt : on
    assert issubclass(MPFRemoteBoard, MPRemoteBoard)

def test_api_click():
    ## click extentsions
    # fmt : off
    from mpflash.vendor.click_aliases import ClickAliasedGroup
    # fmt : on

def test_api_basicgit():
    ## git
    # fmt : off
    import mpflash.basicgit as git
    from mpflash.basicgit import clone

    from mpflash.basicgit import fetch
    from mpflash.basicgit import pull
    from mpflash.basicgit import get_local_tag
    from mpflash.basicgit import get_git_describe
    from mpflash.basicgit import switch_branch
    from mpflash.basicgit import switch_tag
    from mpflash.basicgit import checkout_tag
    from mpflash.basicgit import checkout_commit

    assert callable(clone)
    assert callable(fetch)
    assert callable(pull)
    assert callable(get_local_tag)
    assert callable(get_git_describe)
    assert callable(switch_branch)
    assert callable(switch_tag)
    assert callable(checkout_tag)
    assert callable(checkout_commit)

    # fmt : on
