<template>
  <div style="width:40%">
    <el-card style="max-width: 480px">
      <template #header>
        <div style="font-size:16px;font-weight:bold">
          <span>修改密码</span>
        </div>
      </template>
      <el-form
      ref="formRef" 
      :rules="rules" 
      :model="form" 
      label-width="80px" 
      style="width:100%;padding-right:50px"
      >
      <el-form-item label="原密码" prop="oldPassword">
          <el-input 
          type="password" 
          show-password 
          v-model="form.oldPassword" 
          placeholder="请输入原密码" 
          />
        </el-form-item>
      <el-form-item label="新密码" prop="newPassword">
          <el-input 
          type="password" 
          show-password 
          v-model="form.newPassword" 
          placeholder="请输入新密码" 
          />
        </el-form-item>
      <el-form-item label="确认密码" prop="confirmPassword">
          <el-input 
          type="password" 
          show-password 
          v-model="form.confirmPassword" 
          placeholder="请确认新密码" 
          />
        </el-form-item>
        <el-form-item>  
          <el-button type="primary" :loading="submitting" @click="handleSubmit">保存修改</el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </div>
</template>

<script setup>
import { ref, reactive, } from 'vue'
import { updatePasswordApi } from '@/api/user'
import { ElMessage } from 'element-plus'
import router from '@/router'
import { logout } from '@/utils/auth'
import { useUser } from '@/utils/user'

const { userInfo }=useUser()

const submitting = ref(false)
const formRef = ref(null)

const validatePass=(rule,value,callback)=>{
  if(value === ''){
    callback(new Error('请确认密码'))
  }else{
    if (value!==form.newPassword){
      callback(new Error('确认密码跟新密码不一致'))
    }else{
      callback()
    }
  }
}

const rules = {
  oldPassword: [{ required: true, message: '请输入原密码', trigger: 'blur' },],
  newPassword: [{ required: true, message: '请输入新密码', trigger: 'blur' },],
  confirmPassword: [{ validator:validatePass, message: '请确认新密码', trigger: 'blur' },],
}
const form = reactive({
  oldPassword:'',
  newPassword:'',
  confirmPassword:''
})

const handleSubmit=async()=>{
  const vaild=await formRef.value.validate()
  if (!vaild) return
  submitting.value = true
  try{
    const res=await updatePasswordApi({old_password:form.oldPassword,new_password:form.newPassword})
    if(res.code===200){
      ElMessage.success('修改密码成功')
      logout()
      await router.push('/login')
  ``}
  }finally{
    submitting.value = false
  }
}
</script>

