"""Read-only check of an empty, migrated server and stale browser state."""
from playwright.sync_api import sync_playwright
from browser_support import launch, screenshot_path, server


if __name__ == '__main__':
    with server() as url, sync_playwright() as p:
        browser=launch(p)
        context=browser.new_context(viewport={'width':1440,'height':1000})
        context.add_cookies([{'name':'docflow_auth','value':'old-reset-session','url':url}])
        page=context.new_page()
        errors=[]
        requests=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        page.on('request',lambda r:requests.append(r.url))
        page.add_init_script("""
          localStorage.setItem('docflow.storage_id','old-storage');
          localStorage.setItem('docflow.workspace',JSON.stringify({sources:['removed-document'],target:'removed-template'}));
          localStorage.setItem('docflow.key','not-a-real-key');
        """)
        page.goto(url)
        page.wait_for_function("localStorage.getItem('docflow.key') === null")
        assert page.get_by_role('button',name='Сформировать документ',exact=True).is_disabled()
        assert not any('/api/docs/removed-' in r for r in requests),requests
        assert not any(c['name']=='docflow_auth' for c in context.cookies())
        config=page.request.get(url+'/api/config').json()
        assert config['empty'] and config['schema_version']>=1,config
        page.get_by_role('button',name='Пользователи и проекты',exact=True).click()
        page.get_by_role('button',name='Создать учётную запись',exact=True).wait_for()
        page.get_by_role('button',name='Закрыть',exact=True).click()
        assert not errors,errors
        screenshot=screenshot_path('docflow-ready.png')
        page.screenshot(path=str(screenshot),full_page=True)
        print('Reset browser smoke passed; database remains empty')
        browser.close()
