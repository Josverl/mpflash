# fmt: off



# mpflash APIs
# =================

def test_api_logging():
    ## logging
    # fmt: off
    from mpflash.logger import set_loglevel

    assert callable(set_loglevel)
    # fmt: on

def test_api_versions():
    ## versions
    # fmt : off
    from mpflash.versions import checkedout_version, clean_version, get_preview_mp_version, get_stable_mp_version, micropython_versions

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
    pass
    # fmt : on

def test_api_basicgit():
    ## git
    # fmt : off
    from mpflash.basicgit import (
        checkout_commit,
        checkout_tag,
        clone,
        fetch,
        get_git_describe,
        get_local_tag,
        pull,
        switch_branch,
        switch_tag,
    )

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
